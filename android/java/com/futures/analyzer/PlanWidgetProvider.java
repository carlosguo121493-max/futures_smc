package com.futures.analyzer;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.view.View;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

public class PlanWidgetProvider extends AppWidgetProvider {

    static final String PREFS = "futures_plan_prefs";
    static final String KEY_PLAN = "plan_json";
    private static final int MAX_ROWS = 15;

    @Override
    public void onUpdate(Context context, AppWidgetManager mgr, int[] ids) {
        for (int id : ids) updateOne(context, mgr, id);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        if ("com.futures.analyzer.ACTION_REFRESH".equals(intent.getAction())) {
            updateAll(context);
        }
    }

    static void savePlan(Context ctx, String json) {
        if (json == null) json = "[]";
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        // commit 保证紧接着的提醒重排/开机恢复能立刻读到最新规划
        sp.edit().putString(KEY_PLAN, json).commit();
        updateAll(ctx);
    }

    static void updateAll(Context ctx) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(ctx);
        ComponentName cn = new ComponentName(ctx, PlanWidgetProvider.class);
        int[] ids = mgr.getAppWidgetIds(cn);
        for (int id : ids) updateOne(ctx, mgr, id);
    }

    static void updateOne(Context ctx, AppWidgetManager mgr, int id) {
        RemoteViews rv = new RemoteViews(ctx.getPackageName(), R.layout.widget_plan);

        rv.removeAllViews(R.id.widget_list);

        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        // 刷新卡片前先清理过期/已提醒完的规划(无日期旧数据保留), 保证卡片不残留失效闹钟
        PlanAlarmScheduler.pruneFinished(ctx);
        String raw = sp.getString(KEY_PLAN, "[]");
        JSONArray arr;
        try {
            arr = new JSONArray(raw);
        } catch (Exception e) {
            arr = new JSONArray();
        }
        int n = arr.length();
        // 按闹铃时间排序: 日期 + 当天最早闹铃时刻(alarms 已按时间升序, 取第一条), 正序
        // 让卡片按时间先后依次显示, 而不是写入顺序(否则可能全是同一品种)
        final List<JSONObject> rows = new ArrayList<JSONObject>();
        for (int i = 0; i < n; i++) {
            JSONObject oo = arr.optJSONObject(i);
            if (oo != null) rows.add(oo);
        }
        Collections.sort(rows, new Comparator<JSONObject>() {
            @Override
            public int compare(JSONObject a, JSONObject b) {
                return alarmKey(a).compareTo(alarmKey(b));
            }
        });
        // 日期抬头: 排序后第一条即最早提醒日期, 没有日期再退回"明日"
        String firstDate = rows.isEmpty() ? "" : rows.get(0).optString("date", "");
        rv.setTextViewText(R.id.widget_date, formatDateHeader(firstDate));
        if (n == 0) {
            rv.setTextViewText(R.id.widget_title, "闹铃规划");
            rv.setViewVisibility(R.id.widget_empty, View.VISIBLE);
            rv.setTextViewText(R.id.widget_empty, "还没有规划 · 点此打开 App 添加");
            rv.setViewVisibility(R.id.widget_more, View.GONE);
        } else {
            rv.setTextViewText(R.id.widget_title, "闹铃规划 · " + n + " 条");
            rv.setViewVisibility(R.id.widget_empty, View.GONE);
            int show = Math.min(rows.size(), MAX_ROWS);
            for (int i = 0; i < show; i++) {
                JSONObject o = rows.get(i);
                if (o == null) continue;
                boolean isShort = "short".equals(o.optString("direction", "long"));
                RemoteViews row = new RemoteViews(ctx.getPackageName(), R.layout.widget_row);
                row.setTextViewText(R.id.row_dir, isShort ? "空" : "多");
                row.setInt(R.id.row_dir, "setBackgroundResource",
                        isShort ? R.drawable.badge_short : R.drawable.badge_long);

                String name = o.optString("name", "");
                if (name.isEmpty()) name = o.optString("symbol", "—");
                String contract = o.optString("contract", "");
                String title = name;
                if (!contract.isEmpty() && !contract.equals(name)) {
                    title = name + " " + contract;
                }
                row.setTextViewText(R.id.row_name, title);
                row.setTextViewText(R.id.row_detail, buildDetail(o, isShort));
                rv.addView(R.id.widget_list, row);
            }
            if (n > MAX_ROWS) {
                rv.setViewVisibility(R.id.widget_more, View.VISIBLE);
                rv.setTextViewText(R.id.widget_more, "还有 " + (n - MAX_ROWS) + " 条 · 点击查看全部");
            } else {
                rv.setViewVisibility(R.id.widget_more, View.GONE);
            }
        }

        Intent it = new Intent(ctx, MainActivity.class);
        it.putExtra("tab", "review");
        it.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, 0, it,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        rv.setOnClickPendingIntent(R.id.widget_root, pi);

        mgr.updateAppWidget(id, rv);
    }

    /** 闹铃排序键: 日期 + 当天最早闹铃时刻, 保证按时间先后排列 */
    private static String alarmKey(JSONObject o) {
        String date = o.optString("date", "");
        if (date.length() < 10) date = "9999-99-99"; // 无日期排最后
        String first = "";
        JSONArray alarms = o.optJSONArray("alarms");
        if (alarms != null && alarms.length() > 0) {
            // alarms 未必有序, 取最早一个
            for (int i = 0; i < alarms.length(); i++) {
                String t = alarms.optString(i);
                if (t.length() == 5 && (first.isEmpty() || t.compareTo(first) < 0)) first = t;
            }
        } else {
            JSONArray slots = o.optJSONArray("slots");
            if (slots != null && slots.length() > 0) {
                for (int i = 0; i < slots.length(); i++) {
                    String t = slots.optString(i);
                    if (t.length() == 5 && (first.isEmpty() || t.compareTo(first) < 0)) first = t;
                }
            }
        }
        if (first.isEmpty()) first = "99:99";
        return date + " " + first;
    }

    private static String buildDetail(JSONObject o, boolean isShort) {
        StringBuilder sb = new StringBuilder();
        // 闹铃提醒时段优先展示(时段前10分钟), 由网页侧补进 alarms 字段
        JSONArray alarms = o.optJSONArray("alarms");
        if (alarms != null && alarms.length() > 0) {
            sb.append("⏰ ");
            int m = Math.min(alarms.length(), 4);
            for (int i = 0; i < m; i++) {
                if (i > 0) sb.append(" ");
                sb.append(alarms.optString(i));
            }
            if (alarms.length() > m) sb.append(" …");
        } else {
            // 兼容旧数据: 没有 alarms 时退回显示交易时段
            JSONArray slots = o.optJSONArray("slots");
            if (slots != null && slots.length() > 0) {
                int m = Math.min(slots.length(), 4);
                for (int i = 0; i < m; i++) {
                    if (i > 0) sb.append(" ");
                    sb.append(slots.optString(i));
                }
                if (slots.length() > m) sb.append(" …");
            }
        }
        String pdate = o.optString("date", "");
        if (pdate.length() >= 10 && sb.length() > 0 && sb.indexOf("⏰") >= 0) {
            // 在提醒时刻后补月-日, 多条不同日期时也能分清: ⏰ 12-19 09:00
            sb.insert(sb.indexOf("⏰") + 1, " " + pdate.substring(5));
        }
        double entry = num(o, "entry");
        String zone = o.optString("entryZone", "");
        if (entry > 0) appendPart(sb, "入 " + fmt(entry));
        else if (!zone.isEmpty()) appendPart(sb, "入 " + zone);

        double stop = num(o, "stop");
        if (stop > 0) appendPart(sb, "损 " + fmt(stop));

        double target = num(o, "target");
        if (target > 0) appendPart(sb, "盈 " + fmt(target));

        if (sb.length() == 0) sb.append(isShort ? "做空" : "做多");
        return sb.toString();
    }

    private static String formatDateHeader(String ds) {
        Calendar cal = Calendar.getInstance();
        cal.add(Calendar.DAY_OF_YEAR, 1);
        String[] wk = {"周日", "周一", "周二", "周三", "周四", "周五", "周六"};
        String fallback = String.format(Locale.CHINA, "明日 %02d-%02d %s",
                cal.get(Calendar.MONTH) + 1, cal.get(Calendar.DAY_OF_MONTH),
                wk[cal.get(Calendar.DAY_OF_WEEK) - 1]);
        if (ds == null || ds.length() < 10) return fallback;
        try {
            String[] p = ds.split("-");
            int y = Integer.parseInt(p[0]), m = Integer.parseInt(p[1]), d = Integer.parseInt(p[2]);
            Calendar t = Calendar.getInstance();
            t.set(y, m - 1, d, 0, 0, 0);
            t.set(Calendar.MILLISECOND, 0);
            Calendar now = Calendar.getInstance();
            now.set(Calendar.HOUR_OF_DAY, 0); now.set(Calendar.MINUTE, 0);
            now.set(Calendar.SECOND, 0); now.set(Calendar.MILLISECOND, 0);
            long diff = Math.round((t.getTimeInMillis() - now.getTimeInMillis()) / 86400000.0);
            String rel = diff == 0 ? "今天" : diff == 1 ? "明天" : diff == 2 ? "后天" : wk[t.get(Calendar.DAY_OF_WEEK) - 1];
            return String.format(Locale.CHINA, "%s %02d-%02d %s", rel, m, d, wk[t.get(Calendar.DAY_OF_WEEK) - 1]);
        } catch (Exception e) {
            return fallback;
        }
    }

    private static void appendPart(StringBuilder sb, String part) {
        if (sb.length() > 0) sb.append("  ");
        sb.append(part);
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
        if (Math.abs(v - Math.rint(v)) < 1e-6) {
            return String.valueOf((long) Math.rint(v));
        }
        return String.format(Locale.US, "%.2f", v);
    }
}
