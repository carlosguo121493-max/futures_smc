package com.futures.analyzer;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Calendar;
import java.util.Locale;

/**
 * 方案B：定时轮询信号状态。用 AlarmManager 每天收盘后唤醒，后台 GET /api/signal-stats，
 * 把 recent 交给 SignalNotifier 对比快照。无需服务器推送通道，等效"不打开App也能收到"。
 */
public class SignalPollScheduler {

    private static final String API =
            "https://ab61eefeef900ebc6.app.workbuddy.host/api/signal-stats?refresh=1&limit=200&sharecode=O252TOSNZD";
    private static final String PREFS = "futures_signal_notify";
    private static final String KEY_ENABLED = "poll_enabled";
    private static final int REQ_CODE = 9021;
    // 每天两个时点：日盘收盘后、夜盘收盘后（本地时间）
    private static final int[] HOURS = {15, 21};
    private static final int[] MINUTES = {35, 35};

    /** 开启/关闭定时轮询，并立即排下一次 */
    static void setEnabled(Context ctx, boolean enabled) {
        if (ctx == null) return;
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        sp.edit().putBoolean(KEY_ENABLED, enabled).apply();
        if (enabled) schedule(ctx);
        else cancel(ctx);
    }

    static boolean isEnabled(Context ctx) {
        if (ctx == null) return false;
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_ENABLED, false);
    }

    /** 排下一次轮询：取今天/明天最近的时点，触发后 Receiver 会再排下一次 */
    static void schedule(Context ctx) {
        if (ctx == null || !isEnabled(ctx)) return;
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        long now = System.currentTimeMillis();
        long target = -1;
        for (int i = 0; i < HOURS.length; i++) {
            Calendar c = Calendar.getInstance();
            c.set(Calendar.HOUR_OF_DAY, HOURS[i]);
            c.set(Calendar.MINUTE, MINUTES[i]);
            c.set(Calendar.SECOND, 0);
            c.set(Calendar.MILLISECOND, 0);
            if (c.getTimeInMillis() > now) { target = c.getTimeInMillis(); break; }
        }
        if (target < 0) {
            // 今天两个点都过了，排明天第一个
            Calendar c = Calendar.getInstance();
            c.add(Calendar.DAY_OF_YEAR, 1);
            c.set(Calendar.HOUR_OF_DAY, HOURS[0]);
            c.set(Calendar.MINUTE, MINUTES[0]);
            c.set(Calendar.SECOND, 0);
            c.set(Calendar.MILLISECOND, 0);
            target = c.getTimeInMillis();
        }
        PendingIntent pi = pending(ctx);
        try {
            if (android.os.Build.VERSION.SDK_INT >= 23) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, target, pi);
            } else {
                am.set(AlarmManager.RTC_WAKEUP, target, pi);
            }
        } catch (Exception e) {
            try { am.set(AlarmManager.RTC_WAKEUP, target, pi); } catch (Exception ignore) {}
        }
    }

    static void cancel(Context ctx) {
        if (ctx == null) return;
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am != null) {
            try { am.cancel(pending(ctx)); } catch (Exception ignore) {}
        }
    }

    private static PendingIntent pending(Context ctx) {
        Intent it = new Intent(ctx, SignalPollReceiver.class);
        it.setAction(SignalPollReceiver.ACTION_POLL);
        int flag = PendingIntent.FLAG_UPDATE_CURRENT;
        if (android.os.Build.VERSION.SDK_INT >= 23) flag |= PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getBroadcast(ctx, REQ_CODE, it, flag);
    }

    /** 后台拉取信号台账，返回 recent 数组的 JSON 字符串；失败返回 null */
    static String fetchRecent() {
        HttpURLConnection conn = null;
        try {
            URL url = new URL(API);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(12000);
            conn.setReadTimeout(15000);
            conn.setDoInput(true);
            int code = conn.getResponseCode();
            if (code != 200) return null;
            InputStream in = conn.getInputStream();
            BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) sb.append(line);
            br.close();
            JSONObject root = new JSONObject(sb.toString());
            JSONArray recent = root.optJSONArray("recent");
            return recent != null ? recent.toString() : null;
        } catch (Exception e) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }
}
