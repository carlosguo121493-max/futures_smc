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

/** 桌面「明日推荐」卡片：展示明日观察推荐的品种清单 */
public class RecommendWidgetProvider extends AppWidgetProvider {

    static final String PREFS = "futures_recommend_prefs";
    static final String KEY_RECS = "recs_json";
    private static final int MAX_ROWS = 8;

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

    static void saveRecommend(Context ctx, String json) {
        if (json == null) json = "[]";
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        sp.edit().putString(KEY_RECS, json).apply();
        updateAll(ctx);
    }

    static void updateAll(Context ctx) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(ctx);
        ComponentName cn = new ComponentName(ctx, RecommendWidgetProvider.class);
        int[] ids = mgr.getAppWidgetIds(cn);
        for (int id : ids) updateOne(ctx, mgr, id);
    }

    static void updateOne(Context ctx, AppWidgetManager mgr, int id) {
        RemoteViews rv = new RemoteViews(ctx.getPackageName(), R.layout.widget_recommend);

        Calendar cal = Calendar.getInstance();
        cal.add(Calendar.DAY_OF_YEAR, 1);
        String[] wk = {"周日", "周一", "周二", "周三", "周四", "周五", "周六"};
        String dateStr = String.format(Locale.CHINA, "明日 %02d-%02d %s",
                cal.get(Calendar.MONTH) + 1, cal.get(Calendar.DAY_OF_MONTH),
                wk[cal.get(Calendar.DAY_OF_WEEK) - 1]);
        rv.setTextViewText(R.id.rec_widget_date, dateStr);

        rv.removeAllViews(R.id.rec_widget_list);

        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String raw = sp.getString(KEY_RECS, "[]");
        JSONArray arr;
        try {
            arr = new JSONArray(raw);
        } catch (Exception e) {
            arr = new JSONArray();
        }
        int n = arr.length();
        // 按闹铃时刻排序: 借用的 alarm_time(时段前10分钟)越早越靠前, 没设闹钟的排最后。
        // 让推荐卡和「闹铃规划」卡的时间顺序一致, 而不是写入/评分顺序。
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
        if (n == 0) {
            rv.setTextViewText(R.id.rec_widget_title, "明日推荐");
            rv.setViewVisibility(R.id.rec_widget_empty, View.VISIBLE);
            rv.setTextViewText(R.id.rec_widget_empty, "暂无推荐 · 打开 App 点「刷新推荐」");
            rv.setViewVisibility(R.id.rec_widget_more, View.GONE);
        } else {
            rv.setTextViewText(R.id.rec_widget_title, "明日推荐 · " + n + " 只");
            rv.setViewVisibility(R.id.rec_widget_empty, View.GONE);
            int show = Math.min(rows.size(), MAX_ROWS);
            for (int i = 0; i < show; i++) {
                JSONObject o = rows.get(i);
                if (o == null) continue;
                boolean isDown = "down".equals(o.optString("direction", "up"));
                RemoteViews row = new RemoteViews(ctx.getPackageName(), R.layout.widget_recommend_row);
                row.setTextViewText(R.id.rec_row_dir, isDown ? "空" : "多");
                row.setInt(R.id.rec_row_dir, "setBackgroundResource",
                        isDown ? R.drawable.badge_short : R.drawable.badge_long);

                String name = o.optString("name", "");
                if (name.isEmpty()) name = o.optString("symbol", "—");
                String tag = o.optString("tag", "");
                String title = name;
                if (!tag.isEmpty()) title = name + "  " + tag;
                row.setTextViewText(R.id.rec_row_name, title);
                row.setTextViewText(R.id.rec_row_detail, buildDetail(o, isDown));
                rv.addView(R.id.rec_widget_list, row);
            }
            if (n > MAX_ROWS) {
                rv.setViewVisibility(R.id.rec_widget_more, View.VISIBLE);
                rv.setTextViewText(R.id.rec_widget_more, "还有 " + (n - MAX_ROWS) + " 只 · 点击查看全部");
            } else {
                rv.setViewVisibility(R.id.rec_widget_more, View.GONE);
            }
        }

        Intent it = new Intent(ctx, MainActivity.class);
        it.putExtra("tab", "review");
        it.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, 1, it,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        rv.setOnClickPendingIntent(R.id.rec_widget_root, pi);

        mgr.updateAppWidget(id, rv);
    }

    /** 排序键: 借用的闹铃时刻(HH:mm)越早越靠前; 没设闹钟的排最后 */
    private static String alarmKey(JSONObject o) {
        String t = o.optString("alarm_time", "");
        if (t.length() != 5) return "99:99";
        return t;
    }

    private static String buildDetail(JSONObject o, boolean isDown) {
        StringBuilder sb = new StringBuilder();
        // 借用的闹铃时刻(时段前10分钟)优先展示, 与排序一致
        String alarm = o.optString("alarm_time", "");
        if (alarm.length() == 5) sb.append("⏰ ").append(alarm);
        String state = o.optString("state_cn", "");
        if (!state.isEmpty()) appendPart(sb, state);

        double entry = num(o, "entry_price");
        if (entry > 0) appendPart(sb, "挂 " + fmt(entry));
        double stop = num(o, "stop_price");
        if (stop > 0) appendPart(sb, "损 " + fmt(stop));
        double target = num(o, "target_price");
        if (target > 0) appendPart(sb, "盈 " + fmt(target));

        long score = o.optLong("score", 0);
        if (score > 0) appendPart(sb, "分 " + score);

        if (sb.length() == 0) sb.append(isDown ? "做空" : "做多");
        return sb.toString();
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
