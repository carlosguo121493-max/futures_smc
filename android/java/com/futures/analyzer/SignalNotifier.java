package com.futures.analyzer;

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
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 信号状态变化通知：A(打开App)与B(定时轮询)共用同一份状态快照。
 * 快照存 SharedPreferences，key=信号id，value=状态(status)。
 * 对比出"等待触发→持有中/已止损/已达目标"等实质变化才通知，并去重(变化只提醒一次)。
 */
public class SignalNotifier {

    static final String CHANNEL_ID = "signal_change";
    private static final String PREFS = "futures_signal_notify";
    private static final String KEY_SNAPSHOT = "status_snapshot";
    private static final String KEY_LAST_REMIND = "last_remind_ids";
    private static final String KEY_INITIALIZED = "initialized";
    private static final int NOTIFY_ID = 20212;

    static void ensureChannel(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null || nm.getNotificationChannel(CHANNEL_ID) != null) return;
        NotificationChannel ch = new NotificationChannel(CHANNEL_ID,
                "信号动态", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("持仓入场、止损、止盈等信号状态变化提醒");
        ch.enableVibration(true);
        ch.setShowBadge(true);
        nm.createNotificationChannel(ch);
    }

    /**
     * 对比 recent 数组与快照，状态变化则发一条汇总通知。
     * @param recentJson 信号台账 recent 数组的 JSON 字符串
     * @return 变化条数（仅用于调试/展示，正常为 0 表示无变化）
     */
    static int checkAndNotify(Context ctx, String recentJson) {
        if (ctx == null || recentJson == null) return 0;
        JSONArray arr;
        try {
            arr = new JSONArray(recentJson);
        } catch (Exception e) {
            return 0;
        }
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        Map<String, String> cur = new HashMap<String, String>();
        Map<String, String> info = new HashMap<String, String>(); // id -> 展示文本
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) continue;
            String id = o.optString("id", "");
            if (id.isEmpty()) continue;
            String status = o.optString("status", "");
            cur.put(id, status);
            String name = o.optString("name", o.optString("symbol", ""));
            String cn = o.optString("status_cn", statusCn(status));
            String ret = o.optString("return_pct", "");
            String tail = "";
            if (ret != null && !ret.isEmpty() && !"null".equals(ret)) {
                try {
                    double v = Double.parseDouble(ret);
                    tail = String.format(java.util.Locale.CHINA, " %+.2f%%", v);
                } catch (Exception ignore) {}
            }
            info.put(id, name + " → " + cn + tail);
        }
        if (cur.isEmpty()) return 0;

        boolean initialized = sp.getBoolean(KEY_INITIALIZED, false);
        Set<String> reminded = new HashSet<String>(java.util.Arrays.asList(
                sp.getString(KEY_LAST_REMIND, "").split(",")));
        String[] keys = {"active", "success", "failed", "expired", "skipped"};

        // 首次运行：只建立快照，并把当前已处于结果态的都标记为"已提醒"，
        // 避免把历史全部当成新变化刷屏，也避免第二次检查时旧结果被误报。
        if (!initialized) {
            for (Map.Entry<String, String> e : cur.entrySet()) {
                if (isResult(e.getValue(), keys)) reminded.add(e.getKey() + "|" + e.getValue());
            }
            SharedPreferences.Editor ed = sp.edit();
            ed.putString(KEY_SNAPSHOT, mapToString(cur));
            ed.putString(KEY_LAST_REMIND, join(reminded));
            ed.putBoolean(KEY_INITIALIZED, true);
            ed.apply();
            return 0;
        }

        // 变化判定：当前处于结果态，且该 (id,状态) 组合尚未提醒过。
        // 用 id|status 去重，同一笔信号"等待→持有→止损"的每一次进展都能提醒，且不重复。
        List<String> changes = new ArrayList<String>();
        for (Map.Entry<String, String> e : cur.entrySet()) {
            String id = e.getKey();
            String nowStatus = e.getValue();
            String combo = id + "|" + nowStatus;
            if (isResult(nowStatus, keys) && !reminded.contains(combo)) {
                String line = info.get(id);
                if (line != null) changes.add(line);
                reminded.add(combo);
            }
        }

        // 更新快照与去重集（限制去重集大小，避免长期无限增长）
        SharedPreferences.Editor ed = sp.edit();
        ed.putString(KEY_SNAPSHOT, mapToString(cur));
        if (reminded.size() > 500) {
            java.util.List<String> list = new ArrayList<String>(reminded);
            reminded = new HashSet<String>(list.subList(list.size() - 400, list.size()));
        }
        ed.putString(KEY_LAST_REMIND, join(reminded));
        ed.apply();

        if (changes.isEmpty()) return 0;
        showSummary(ctx, changes);
        return changes.size();
    }

    private static void showSummary(Context ctx, List<String> changes) {
        ensureChannel(ctx);
        int n = changes.size();
        String title = "信号动态 · " + n + " 笔有新进展";
        StringBuilder body = new StringBuilder();
        for (int i = 0; i < changes.size(); i++) {
            if (i > 0) body.append("\n");
            body.append("• ").append(changes.get(i));
        }
        body.append("\n\n点开查看交易复盘");

        Intent open = new Intent(ctx, MainActivity.class);
        open.putExtra("tab", "review");
        open.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, NOTIFY_ID, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(ctx, CHANNEL_ID)
                : new Notification.Builder(ctx);
        b.setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(changes.get(0))
                .setStyle(new Notification.BigTextStyle().bigText(body.toString()))
                .setAutoCancel(true)
                .setContentIntent(pi)
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setPriority(Notification.PRIORITY_HIGH);
        if (Build.VERSION.SDK_INT < 26) b.setDefaults(Notification.DEFAULT_ALL);
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(NOTIFY_ID, b.build());
        } catch (Exception ignore) {}
    }

    private static boolean isResult(String status, String[] keys) {
        if (status == null) return false;
        for (String k : keys) if (k.equals(status)) return true;
        return false;
    }

    private static String statusCn(String s) {
        if (s == null) return "";
        if ("active".equals(s)) return "持有中";
        if ("success".equals(s)) return "已达目标";
        if ("failed".equals(s)) return "已止损";
        if ("expired".equals(s)) return "未触发失效";
        if ("skipped".equals(s)) return "跳空放弃";
        if ("waiting".equals(s)) return "等待触发";
        return s;
    }

    private static Map<String, String> loadMap(String raw) {
        Map<String, String> m = new HashMap<String, String>();
        if (raw == null || raw.isEmpty()) return m;
        for (String pair : raw.split(";")) {
            int i = pair.indexOf('=');
            if (i > 0) m.put(pair.substring(0, i), pair.substring(i + 1));
        }
        return m;
    }

    private static String mapToString(Map<String, String> m) {
        StringBuilder sb = new StringBuilder();
        for (Map.Entry<String, String> e : m.entrySet()) {
            if (sb.length() > 0) sb.append(';');
            sb.append(e.getKey()).append('=').append(e.getValue());
        }
        return sb.toString();
    }

    private static String join(Set<String> set) {
        StringBuilder sb = new StringBuilder();
        for (String s : set) {
            if (s == null || s.isEmpty()) continue;
            if (sb.length() > 0) sb.append(',');
            sb.append(s);
        }
        return sb.toString();
    }
}
