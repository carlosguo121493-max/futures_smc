package com.futures.analyzer;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;
import java.util.Locale;

/** 闹钟提醒 → App 内置提醒：按所选日期，在每个时段前 10 分钟通过系统通知提醒（无日期旧数据保持每日顺延） */
public class PlanAlarmScheduler {

    static final String ACTION_REMIND = "com.futures.analyzer.ACTION_PLAN_REMIND";
    static final String CHANNEL_ID = "plan_alarm";
    private static final String META_PREFS = "futures_alarm_meta";
    private static final String KEY_CODES = "scheduled_codes";

    static void ensureChannel(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null || nm.getNotificationChannel(CHANNEL_ID) != null) return;
        NotificationChannel ch = new NotificationChannel(CHANNEL_ID,
                "闹钟提醒", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("按所选日期，在交易时段开始前 10 分钟提醒");
        ch.enableVibration(true);
        ch.setShowBadge(true);
        nm.createNotificationChannel(ch);
    }

    /** 按最新规划重排所有提醒（先取消旧的，再排下一次触发时间） */
    static void scheduleAll(Context ctx) {
        if (ctx == null) return;
        SharedPreferences planSp = ctx.getSharedPreferences(PlanWidgetProvider.PREFS, Context.MODE_PRIVATE);
        scheduleAll(ctx, planSp.getString(PlanWidgetProvider.KEY_PLAN, "[]"));
    }

    static void scheduleAll(Context ctx, String raw) {
        if (ctx == null) return;
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        ensureChannel(ctx);
        SharedPreferences meta = ctx.getSharedPreferences(META_PREFS, Context.MODE_PRIVATE);

        // 取消上次排的全部提醒
        String oldCodes = meta.getString(KEY_CODES, "");
        if (!oldCodes.isEmpty()) {
            for (String s : oldCodes.split(",")) {
                try {
                    int code = Integer.parseInt(s.trim());
                    PendingIntent oldPi = buildPending(ctx, code, null);
                    am.cancel(oldPi);
                    oldPi.cancel();
                } catch (Exception ignore) {
                }
            }
        }

        List<Integer> newCodes = new ArrayList<>();
        if (raw == null || raw.trim().isEmpty()) raw = "[]";
        JSONArray arr;
        try {
            arr = new JSONArray(raw);
        } catch (Exception e) {
            arr = new JSONArray();
        }
        long now = System.currentTimeMillis();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            JSONArray slots = o.optJSONArray("slots");
            if (slots == null || slots.length() == 0) continue;
            JSONArray alarms = o.optJSONArray("alarms");
            String planId = o.optString("id", "p" + i);
            String planDate = o.optString("date", "");
            int[] ymd = parseYMD(planDate);
            for (int j = 0; j < slots.length(); j++) {
                String slot = slots.optString(j, "");
                if (slot.isEmpty()) continue;
                String alarm = (alarms != null && j < alarms.length()) ? alarms.optString(j, "") : "";
                if (alarm.isEmpty()) alarm = minus10(slot);
                int[] hm = parseHM(alarm);
                if (hm == null) continue;
                Calendar cal = Calendar.getInstance();
                if (ymd != null) {
                    // 指定日期的一次性提醒: 该日期/时刻已过则跳过, 不顺延到明天
                    cal.set(Calendar.YEAR, ymd[0]);
                    cal.set(Calendar.MONTH, ymd[1] - 1);
                    cal.set(Calendar.DAY_OF_MONTH, ymd[2]);
                    cal.set(Calendar.HOUR_OF_DAY, hm[0]);
                    cal.set(Calendar.MINUTE, hm[1]);
                    cal.set(Calendar.SECOND, 0);
                    cal.set(Calendar.MILLISECOND, 0);
                    if (cal.getTimeInMillis() <= now + 1500L) continue;
                } else {
                    // 旧数据没有日期: 保持原逻辑(下一次到点, 响后每日顺延)
                    cal.set(Calendar.HOUR_OF_DAY, hm[0]);
                    cal.set(Calendar.MINUTE, hm[1]);
                    cal.set(Calendar.SECOND, 0);
                    cal.set(Calendar.MILLISECOND, 0);
                    if (cal.getTimeInMillis() <= now + 1500L) cal.add(Calendar.DAY_OF_YEAR, 1);
                }
                int code = stableCode(planId + "|" + planDate + "|" + slot + "|" + alarm);
                Intent intent = new Intent(ctx, PlanAlarmReceiver.class);
                intent.setAction(ACTION_REMIND);
                intent.putExtra("code", code);
                intent.putExtra("plan", o.toString());
                intent.putExtra("slot", slot);
                intent.putExtra("alarm", alarm);
                intent.putExtra("planDate", planDate);
                PendingIntent pi = PendingIntent.getBroadcast(ctx, code, intent,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
                if (setAlarm(am, cal.getTimeInMillis(), pi) && !newCodes.contains(code)) {
                    newCodes.add(code);
                }
            }
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < newCodes.size(); i++) {
            if (i > 0) sb.append(',');
            sb.append(newCodes.get(i));
        }
        meta.edit().putString(KEY_CODES, sb.toString()).apply();
    }

    /**
     * 自动清理已过期/已提醒完的规划, 写回 SharedPreferences。
     * 规则与网页端一致: 有日期且日期早于今天=过期; 日期=今天且所有闹铃时刻都已过=已提醒完。
     * 无日期旧数据(每日顺延)保留。返回是否有删除。不刷新卡片(避免递归, 由调用方决定)。
     */
    static boolean pruneFinished(Context ctx) {
        if (ctx == null) return false;
        SharedPreferences sp = ctx.getSharedPreferences(PlanWidgetProvider.PREFS, Context.MODE_PRIVATE);
        String raw = sp.getString(PlanWidgetProvider.KEY_PLAN, "[]");
        JSONArray arr;
        try { arr = new JSONArray(raw); } catch (Exception e) { return false; }
        long now = System.currentTimeMillis();
        JSONArray kept = new JSONArray();
        boolean changed = false;
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            if (isFinished(o, now)) { changed = true; continue; }
            kept.put(o);
        }
        if (changed) {
            sp.edit().putString(PlanWidgetProvider.KEY_PLAN, kept.toString()).commit();
        }
        return changed;
    }

    /** 一条规划是否已过期/已提醒完(所有闹铃时刻都过了) */
    private static boolean isFinished(JSONObject o, long now) {
        String ds = o.optString("date", "");
        int[] ymd = parseYMD(ds);
        if (ymd == null) return false; // 无日期旧数据: 保留
        Calendar day = Calendar.getInstance();
        day.set(ymd[0], ymd[1] - 1, ymd[2], 0, 0, 0);
        day.set(Calendar.MILLISECOND, 0);
        Calendar today = Calendar.getInstance();
        today.set(Calendar.HOUR_OF_DAY, 0);
        today.set(Calendar.MINUTE, 0);
        today.set(Calendar.SECOND, 0);
        today.set(Calendar.MILLISECOND, 0);
        long d = day.getTimeInMillis(), t = today.getTimeInMillis();
        if (d < t) return true;   // 日期早于今天
        if (d > t) return false;  // 未来日期
        // 今天: 所有闹铃时刻(时段前10分钟)都过了才算提醒完
        JSONArray alarms = o.optJSONArray("alarms");
        if (alarms == null || alarms.length() == 0) return false;
        for (int i = 0; i < alarms.length(); i++) {
            int[] hm = parseHM(alarms.optString(i));
            if (hm == null) continue;
            Calendar ac = Calendar.getInstance();
            ac.set(ymd[0], ymd[1] - 1, ymd[2], hm[0], hm[1], 0);
            ac.set(Calendar.MILLISECOND, 0);
            if (ac.getTimeInMillis() >= now) return false; // 还有闹铃未到
        }
        return true;
    }

    /** 某条提醒响过之后: 指定日期的一次性提醒不再顺延; 无日期的旧数据排到明天同一时刻 */
    static void rescheduleAfterFired(Context ctx, Intent fired) {
        if (ctx == null || fired == null) return;
        String fixedDate = fired.getStringExtra("planDate");
        if (fixedDate != null && !fixedDate.trim().isEmpty()) return;
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        int code = fired.getIntExtra("code", 0);
        int[] hm = parseHM(fired.getStringExtra("alarm"));
        if (code == 0 || hm == null) return;
        Calendar cal = Calendar.getInstance();
        cal.set(Calendar.HOUR_OF_DAY, hm[0]);
        cal.set(Calendar.MINUTE, hm[1]);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);
        long now = System.currentTimeMillis();
        if (cal.getTimeInMillis() <= now) cal.add(Calendar.DAY_OF_YEAR, 1);
        // 正常排到明天；若系统延迟到跨天后才回调，则继续顺延
        while (cal.getTimeInMillis() <= now + 60000L) cal.add(Calendar.DAY_OF_YEAR, 1);
        Intent next = new Intent(fired);
        PendingIntent pi = PendingIntent.getBroadcast(ctx, code, next,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        setAlarm(am, cal.getTimeInMillis(), pi);
    }

    private static boolean setAlarm(AlarmManager am, long triggerAt, PendingIntent pi) {
        try {
            if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pi);
            } else {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pi);
            }
            return true;
        } catch (SecurityException se) {
            try {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAt, pi);
                return true;
            } catch (Exception ignore) {
                return false;
            }
        } catch (Exception e) {
            return false;
        }
    }

    static void showReminder(Context ctx, Intent intent) {
        if (ctx == null || intent == null) return;
        ensureChannel(ctx);
        JSONObject o;
        try {
            o = new JSONObject(intent.getStringExtra("plan"));
        } catch (Exception e) {
            return;
        }
        String slot = safe(intent.getStringExtra("slot"));
        String alarm = safe(intent.getStringExtra("alarm"));
        String planDate = safe(intent.getStringExtra("planDate"));
        String md = planDate.length() >= 10 ? planDate.substring(5) : planDate;
        String name = o.optString("name", "");
        String symbol = o.optString("symbol", "");
        if (name.isEmpty()) name = symbol.isEmpty() ? "期货" : symbol;
        boolean isShort = "short".equals(o.optString("direction", "long"));
        String dirTxt = isShort ? "做空" : "做多";
        String contract = o.optString("contract", "");
        String title = "闹钟提醒 · " + name + " " + dirTxt + " " + slot;

        StringBuilder body = new StringBuilder();
        body.append("⏰ ").append(md.isEmpty() ? "" : md + " ").append(alarm).append(" 提醒（").append(slot).append(" 时段前 10 分钟）");
        body.append("\n方向：").append(dirTxt);
        if (!symbol.isEmpty()) body.append(" · ").append(symbol);
        if (!contract.isEmpty() && !contract.equals(symbol)) body.append(" · ").append(contract);

        List<String> prices = new ArrayList<>();
        double entry = num(o, "entry");
        String zone = o.optString("entryZone", "");
        if (entry > 0) prices.add("挂单/入场参考 " + fmt(entry));
        else if (!zone.isEmpty()) prices.add("入场 " + zone);
        double stop = num(o, "stop");
        if (stop > 0) prices.add("止损 " + fmt(stop));
        double target = num(o, "target");
        if (target > 0) prices.add("止盈 " + fmt(target));
        if (!prices.isEmpty()) {
            body.append("\n");
            for (int i = 0; i < prices.size(); i++) {
                if (i > 0) body.append(" · ");
                body.append(prices.get(i));
            }
        }
        String timing = o.optString("timing", "");
        if (!timing.isEmpty()) body.append("\n挂单方式：").append(timing);
        String note = o.optString("timingNote", "");
        if (!note.isEmpty()) body.append("\n触发说明：").append(note);
        body.append("\n来自「闹钟提醒」App 通知");

        int code = intent.getIntExtra("code", 0);
        if (code == 0) code = (int) (System.currentTimeMillis() & 0x3fffffff);
        Intent open = new Intent(ctx, MainActivity.class);
        open.putExtra("tab", "review");
        open.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent content = PendingIntent.getActivity(ctx, code, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(ctx, CHANNEL_ID)
                : new Notification.Builder(ctx);
        b.setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
                .setContentTitle(title)
                .setContentText((md.isEmpty() ? "" : md + " ") + alarm + " 提醒 · " + name + " " + dirTxt + " · " + slot)
                .setStyle(new Notification.BigTextStyle().bigText(body.toString().trim()))
                .setAutoCancel(true)
                .setContentIntent(content)
                .setCategory(Notification.CATEGORY_REMINDER)
                .setPriority(Notification.PRIORITY_HIGH);
        if (Build.VERSION.SDK_INT < 26) {
            b.setDefaults(Notification.DEFAULT_ALL);
        }
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(code, b.build());
        } catch (Exception ignore) {
        }
    }

    private static PendingIntent buildPending(Context ctx, int code, Intent intent) {
        if (intent == null) {
            intent = new Intent(ctx, PlanAlarmReceiver.class);
            intent.setAction(ACTION_REMIND);
        }
        return PendingIntent.getBroadcast(ctx, code, intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static int stableCode(String key) {
        int h = key.hashCode() & 0x7fffffff;
        return h == 0 ? 1001 : h;
    }

    private static int[] parseYMD(String s) {
        if (s == null) return null;
        String[] p = s.trim().split("-");
        if (p.length < 3) return null;
        try {
            int y = Integer.parseInt(p[0]);
            int m = Integer.parseInt(p[1]);
            int d = Integer.parseInt(p[2]);
            if (y < 2000 || y > 2100 || m < 1 || m > 12 || d < 1 || d > 31) return null;
            return new int[]{y, m, d};
        } catch (Exception e) {
            return null;
        }
    }

    private static int[] parseHM(String s) {
        if (s == null) return null;
        String[] p = s.trim().split(":");
        if (p.length < 2) return null;
        try {
            int h = Integer.parseInt(p[0]);
            int m = Integer.parseInt(p[1]);
            if (h < 0 || h > 23 || m < 0 || m > 59) return null;
            return new int[]{h, m};
        } catch (Exception e) {
            return null;
        }
    }

    private static String minus10(String slot) {
        int[] hm = parseHM(slot);
        if (hm == null) return "";
        int t = hm[0] * 60 + hm[1] - 10;
        if (t < 0) t += 1440;
        return String.format(Locale.US, "%02d:%02d", t / 60, t % 60);
    }

    private static String safe(String s) {
        return s == null ? "" : s;
    }

    private static double num(JSONObject o, String key) {
        try {
            double v = o.optDouble(key, Double.NaN);
            return Double.isNaN(v) ? 0 : v;
        } catch (Exception e) {
            return 0;
        }
    }

    private static String fmt(double v) {
        if (Math.abs(v - Math.rint(v)) < 1e-6) return String.valueOf((long) Math.rint(v));
        return String.format(Locale.US, "%.2f", v);
    }
}
