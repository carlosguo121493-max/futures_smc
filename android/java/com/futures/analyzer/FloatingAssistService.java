package com.futures.analyzer;

import android.accessibilityservice.AccessibilityService;
import android.view.accessibility.AccessibilityEvent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 同花顺悬浮辅助（无障碍服务）
 *
 * 授权一次后，可在同花顺等行情 App 上层显示可拖动的悬浮球：
 *  - 自动读取当前界面文字识别正在看的品种（与网页同步的品种表匹配）
 *  - 自选清单（网页维护 + 悬浮辅助内一键加入，双向同步）
 *  - 一键「做多 / 做空」评估：请求 /api/quick-eval，悬浮小窗给出入场体检结论
 *  - 「看趋势」：拉起本 App 并直达该品种走势分析页
 *
 * 红线：只做评估与跳转，不模拟点击同花顺下单按钮、不自动交易。
 */
public class FloatingAssistService extends AccessibilityService {

    static final String PREFS = "futures_assist_prefs";
    static final String KEY_WATCHLIST = "watchlist_json";   // [{"symbol","name"}]
    static final String KEY_WATCH_PENDING = "watch_pending_json"; // 悬浮辅助新增、待网页合并的条目
    static final String KEY_VARIETIES = "varieties_json";   // [{"symbol","name","search"}]
    static final String API_BASE = "https://ab61eefeef900ebc6.app.workbuddy.host";
    static final String SHARE = "O252TOSNZD";

    private static final String BG = "#0b1220";
    private static final String CARD = "#142036";
    private static final String BORDER = "#2a3d60";
    private static final String TEXT = "#e6f2ff";
    private static final String SUB = "#93a4c4";
    private static final String BLUE = "#38bdf8";
    private static final String UP = "#ff6b7a";    // 国内涨红
    private static final String DOWN = "#3fb950";  // 国内跌绿

    private WindowManager wm;
    private WindowManager.LayoutParams ballLp;
    private TextView ball;
    private View panel;   // null 表示未展开
    private final Handler main = new Handler(Looper.getMainLooper());
    private String currentSymbol = "";
    private String currentName = "";
    private long lastScan = 0;

    @Override
    public void onServiceConnected() {
        super.onServiceConnected();
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        showBall();
        Toast.makeText(this, "同花顺悬浮辅助已开启", Toast.LENGTH_SHORT).show();
    }

    /** 无障碍服务是否已开启：直接查系统已启用列表，最准确 */
    public static boolean isEnabled(Context ctx) {
        if (ctx == null) return false;
        try {
            String enabled = Settings.Secure.getString(ctx.getContentResolver(),
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            if (enabled == null) return false;
            String flat = ctx.getPackageName() + "/" + FloatingAssistService.class.getName();
            return enabled.contains(flat);
        } catch (Exception e) {
            return false;
        }
    }

    static void setEnabled(Context ctx, boolean on) {
        // 状态以系统设置为准，此处仅保留占位以兼容旧调用
    }

    static void saveWatchlist(Context ctx, String json) {
        if (ctx == null) return;
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_WATCHLIST, json).apply();
    }

    static boolean inWatchlist(Context ctx, String symbol) {
        if (ctx == null || symbol == null || symbol.isEmpty()) return false;
        try {
            JSONArray arr = new JSONArray(ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                    .getString(KEY_WATCHLIST, "[]"));
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o != null && symbol.equals(o.optString("symbol", ""))) return true;
            }
        } catch (Exception ignore) {}
        return false;
    }

    /** 悬浮辅助内把识别到的品种加入自选，并记一条 pending 供网页启动时合并回 localStorage */
    static boolean addWatchlist(Context ctx, String symbol, String name) {
        if (ctx == null || symbol == null || symbol.isEmpty() || "MARKET".equals(symbol)) return false;
        android.content.SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        try {
            JSONArray arr = new JSONArray(sp.getString(KEY_WATCHLIST, "[]"));
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o != null && symbol.equals(o.optString("symbol", ""))) return false;
            }
            JSONObject item = new JSONObject();
            item.put("symbol", symbol);
            item.put("name", (name == null || name.isEmpty()) ? symbol : name);
            arr.put(item);
            JSONArray pend = new JSONArray(sp.getString(KEY_WATCH_PENDING, "[]"));
            pend.put(item);
            sp.edit().putString(KEY_WATCHLIST, arr.toString())
                     .putString(KEY_WATCH_PENDING, pend.toString()).apply();
            return true;
        } catch (Exception e) { return false; }
    }

    /** 网页拉取并清空待合并的自选条目 */
    static String takePendingWatch(Context ctx) {
        if (ctx == null) return "[]";
        android.content.SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String s = sp.getString(KEY_WATCH_PENDING, "[]");
        sp.edit().remove(KEY_WATCH_PENDING).apply();
        return s;
    }

    static void saveVarieties(Context ctx, String json) {
        if (ctx == null) return;
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_VARIETIES, json).apply();
    }

    // ---------------- 悬浮球 ----------------
    private void showBall() {
        if (ball != null || wm == null) return;
        ball = new TextView(this);
        ball.setText("📊");
        ball.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 20);
        ball.setGravity(Gravity.CENTER);
        ball.setBackgroundColor(Color.parseColor(BLUE));
        int size = dp(46);
        ball.setBackground(createRoundBg(Color.parseColor("#1d4ed8"), size / 2));
        ball.setElevation(dp(6));
        ball.setOnTouchListener(new View.OnTouchListener() {
            float dx = 0, dy = 0, sx = 0, sy = 0;
            boolean moved = false;
            @Override
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getAction()) {
                    case MotionEvent.ACTION_DOWN:
                        sx = e.getRawX(); sy = e.getRawY();
                        dx = ballLp.x; dy = ballLp.y; moved = false;
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        float nx = dx + (e.getRawX() - sx);
                        float ny = dy + (e.getRawY() - sy);
                        if (Math.abs(nx - dx) > 6 || Math.abs(ny - dy) > 6) moved = true;
                        ballLp.x = (int) nx; ballLp.y = (int) ny;
                        try { wm.updateViewLayout(ball, ballLp); } catch (Exception ignore) {}
                        return true;
                    case MotionEvent.ACTION_UP:
                        if (!moved) togglePanel();
                        return true;
                }
                return false;
            }
        });
        ballLp = new WindowManager.LayoutParams(
                size, size,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT);
        ballLp.gravity = Gravity.TOP | Gravity.START;
        ballLp.x = wm.getDefaultDisplay().getWidth() - size - dp(10);
        ballLp.y = dp(180);
        try { wm.addView(ball, ballLp); } catch (Exception e) { ball = null; }
    }

    private void togglePanel() {
        if (panel != null) {
            closePanel();
        } else {
            detectCurrent();
            showPanel();
        }
    }

    private void closePanel() {
        if (panel != null && wm != null) {
            try { wm.removeView(panel); } catch (Exception ignore) {}
            panel = null;
        }
    }

    // ---------------- 品种识别 ----------------
    private static class TextPiece {
        final String text;
        final int top;
        TextPiece(String text, int top) { this.text = text; this.top = top; }
    }
    private static final Pattern CONTRACT_RE = Pattern.compile("([A-Za-z]{1,2})\\s*(\\d{3,4})");

    /**
     * 识别当前品种：优先按屏幕顶部标题栏的合约代码（如 MA2703 -> MA），再按顶部中文名，
     * 最后才全屏兜底。避免行情列表/资讯里别处的品种名（如"螺纹钢"）抢占当前品种。
     */
    private void detectCurrent() {
        long now = System.currentTimeMillis();
        if (now - lastScan < 1500) return;
        lastScan = now;
        currentSymbol = "";
        currentName = "";
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return;
        List<TextPiece> pieces = new ArrayList<TextPiece>();
        collectText(root, pieces, 0);
        try { root.recycle(); } catch (Exception ignore) {}
        if (pieces.isEmpty()) return;
        Collections.sort(pieces, new Comparator<TextPiece>() {
            @Override public int compare(TextPiece a, TextPiece b) { return a.top - b.top; }
        });
        int screenH = wm != null ? wm.getDefaultDisplay().getHeight() : 1600;
        int topZone = (int) (screenH * 0.26);
        StringBuilder topSb = new StringBuilder(), allSb = new StringBuilder();
        for (TextPiece p : pieces) {
            allSb.append(p.text).append(' ');
            if (p.top <= topZone) topSb.append(p.text).append(' ');
        }
        JSONArray vs;
        try {
            vs = new JSONArray(getSharedPreferences(PREFS, MODE_PRIVATE)
                    .getString(KEY_VARIETIES, "[]"));
        } catch (Exception e) { return; }
        // 品种代码前缀 -> {symbol, name}，如 MA -> {MA0, 甲醇}
        java.util.HashMap<String, String[]> codeMap = new java.util.HashMap<String, String[]>();
        for (int i = 0; i < vs.length(); i++) {
            JSONObject o = vs.optJSONObject(i);
            if (o == null) continue;
            String sym = o.optString("symbol", "");
            String nm = o.optString("name", "");
            if ("MARKET".equals(sym) || nm.length() < 2) continue;
            String prefix = sym.replaceAll("[^A-Za-z]", "").toUpperCase(Locale.US);
            if (prefix.length() >= 1 && !codeMap.containsKey(prefix)) {
                codeMap.put(prefix, new String[]{sym, nm});
            }
        }
        String[] hit = null;
        if (topSb.length() > 0) hit = matchByCode(topSb.toString(), codeMap);
        if (hit == null && topSb.length() > 0) hit = matchByName(topSb.toString(), vs);
        if (hit == null) {
            for (TextPiece p : pieces) {
                hit = matchByCode(p.text, codeMap);
                if (hit != null) break;
            }
        }
        if (hit == null) hit = matchByName(allSb.toString(), vs);
        if (hit != null) {
            currentSymbol = hit[0];
            currentName = hit[1];
        }
    }

    private static String[] matchByCode(String s, java.util.Map<String, String[]> codeMap) {
        if (s == null || s.isEmpty()) return null;
        Matcher m = CONTRACT_RE.matcher(s);
        while (m.find()) {
            String[] v = codeMap.get(m.group(1).toUpperCase(Locale.US));
            if (v != null) return v;
        }
        return null;
    }

    private static String[] matchByName(String text, JSONArray vs) {
        String bestSym = "", bestName = "";
        int bestLen = 0;
        for (int i = 0; i < vs.length(); i++) {
            JSONObject o = vs.optJSONObject(i);
            if (o == null) continue;
            String sym = o.optString("symbol", "");
            String nm = o.optString("name", "");
            String search = o.optString("search", "");
            if ("MARKET".equals(sym) || nm.length() < 2) continue;
            if (text.contains(nm) && nm.length() > bestLen) {
                bestLen = nm.length(); bestSym = sym; bestName = nm;
            } else if (!search.isEmpty()) {
                for (String kw : search.split("\\|")) {
                    // 仅接受含中文的别名，避免英文缩写误命中
                    if (kw.length() >= 2 && hasChinese(kw) && text.contains(kw) && kw.length() > bestLen) {
                        bestLen = kw.length(); bestSym = sym; bestName = nm;
                        break;
                    }
                }
            }
        }
        return bestLen > 0 ? new String[]{bestSym, bestName} : null;
    }

    private static boolean hasChinese(String s) {
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c >= 0x4E00 && c <= 0x9FFF) return true;
        }
        return false;
    }

    private static void collectText(AccessibilityNodeInfo node, List<TextPiece> out, int depth) {
        if (node == null || depth > 18) return;
        CharSequence t = node.getText();
        if (t != null && t.length() > 0 && t.length() < 80) {
            String s = t.toString().trim();
            // 跳过本悬浮面板自身文字，避免把上次识别/自选品种读回去
            if (!s.contains("同花顺悬浮辅助") && !s.contains("识别到当前品种")
                    && !s.contains("自选品种") && !s.contains("做多评估")
                    && !s.contains("加入自选") && !s.contains("已在自选")) {
                Rect r = new Rect();
                try { node.getBoundsInScreen(r); } catch (Exception ignore) {}
                out.add(new TextPiece(s, r.top));
            }
        }
        int n = node.getChildCount();
        for (int i = 0; i < n && i < 120; i++) {
            collectText(node.getChild(i), out, depth + 1);
        }
    }

    // ---------------- 悬浮面板 ----------------
    private void showPanel() {
        closePanel();
        if (wm == null) return;
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackground(createRoundBg(Color.parseColor(BG), dp(12)));
        root.setPadding(dp(12), dp(10), dp(12), dp(10));
        root.setElevation(dp(10));

        int w = Math.min(wm.getDefaultDisplay().getWidth() - dp(24), dp(340));
        // 标题栏
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = tv("📊 同花顺悬浮辅助", 13, TEXT, true);
        title.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        head.addView(title);
        TextView close = tv("✕", 15, SUB, true);
        close.setPadding(dp(8), 0, 0, 0);
        close.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { closePanel(); }
        });
        head.addView(close);
        root.addView(head);

        // 当前识别品种
        LinearLayout curBox = new LinearLayout(this);
        curBox.setOrientation(LinearLayout.VERTICAL);
        curBox.setBackground(createRoundBg(Color.parseColor(CARD), dp(8)));
        curBox.setPadding(dp(9), dp(8), dp(9), dp(8));
        LinearLayout.LayoutParams curLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        curLp.topMargin = dp(8);
        curBox.setLayoutParams(curLp);
        if (!currentSymbol.isEmpty()) {
            curBox.addView(tv("识别到当前品种", 10, SUB, false));
            curBox.addView(tv(currentName + "  " + currentSymbol, 14, BLUE, true));
            curBox.addView(actionRow(currentSymbol, currentName));
            final boolean inWl = inWatchlist(this, currentSymbol);
            Button addBtn = miniBtn(inWl ? "★ 已在自选" : "☆ 加入自选",
                    inWl ? SUB : "#fbbf24", new View.OnClickListener() {
                        @Override public void onClick(View v) {
                            boolean ok = addWatchlist(FloatingAssistService.this, currentSymbol, currentName);
                            Toast.makeText(FloatingAssistService.this,
                                    ok ? "已加入自选：" + currentName + "（回到 App 自动同步）"
                                       : (inWatchlist(FloatingAssistService.this, currentSymbol)
                                            ? currentName + " 已在自选中" : "加入自选失败"),
                                    Toast.LENGTH_SHORT).show();
                            showPanel();
                        }
                    });
            LinearLayout.LayoutParams abLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, dp(30));
            abLp.topMargin = dp(4);
            addBtn.setLayoutParams(abLp);
            curBox.addView(addBtn);
        } else {
            curBox.addView(tv("未识别到当前品种（可在下方自选里选，或切到同花顺行情页再点开）", 10, SUB, false));
        }
        root.addView(curBox);

        // 自选清单
        TextView wsTitle = tv("⭐ 自选品种（网页 / 悬浮辅助维护）", 11, SUB, true);
        LinearLayout.LayoutParams wtLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        wtLp.topMargin = dp(9);
        wsTitle.setLayoutParams(wtLp);
        root.addView(wsTitle);

        ScrollView sc = new ScrollView(this);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        JSONArray wl;
        try {
            wl = new JSONArray(getSharedPreferences(PREFS, MODE_PRIVATE)
                    .getString(KEY_WATCHLIST, "[]"));
        } catch (Exception e) { wl = new JSONArray(); }
        if (wl.length() == 0) {
            list.addView(tv("还没有自选：点上方「☆ 加入自选」，或在 App 自选页添加", 10, SUB, false));
        } else {
            for (int i = 0; i < wl.length(); i++) {
                JSONObject o = wl.optJSONObject(i);
                if (o == null) continue;
                final String sym = o.optString("symbol", "");
                final String nm = o.optString("name", sym);
                if (sym.isEmpty()) continue;
                LinearLayout item = new LinearLayout(this);
                item.setOrientation(LinearLayout.VERTICAL);
                item.setBackground(createRoundBg(Color.parseColor(CARD), dp(7)));
                item.setPadding(dp(8), dp(6), dp(8), dp(6));
                LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                ilp.bottomMargin = dp(6);
                item.setLayoutParams(ilp);
                item.addView(tv(nm + "  " + sym, 11, TEXT, true));
                item.addView(actionRow(sym, nm));
                list.addView(item);
            }
        }
        sc.addView(list);
        LinearLayout.LayoutParams scLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(230));
        scLp.topMargin = dp(4);
        sc.setLayoutParams(scLp);
        root.addView(sc);

        TextView foot = tv("仅做入场体检评估与跳转，不模拟下单 · 历史统计非预测", 9, SUB, false);
        LinearLayout.LayoutParams fLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        fLp.topMargin = dp(7);
        foot.setLayoutParams(fLp);
        root.addView(foot);

        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                w, WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        lp.x = Math.max(dp(8), Math.min(ballLp.x - dp(120), wm.getDefaultDisplay().getWidth() - w - dp(8)));
        lp.y = Math.max(dp(8), ballLp.y - dp(30));
        panel = root;
        try { wm.addView(panel, lp); } catch (Exception e) { panel = null; }
    }

    /** 一行三个操作：做多 / 做空 / 看趋势 */
    private LinearLayout actionRow(final String sym, final String nm) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(miniBtn("▲ 做多评估", UP, new View.OnClickListener() {
            @Override public void onClick(View v) { quickEval(sym, nm, "long"); } }));
        row.addView(miniBtn("▼ 做空评估", DOWN, new View.OnClickListener() {
            @Override public void onClick(View v) { quickEval(sym, nm, "short"); } }));
        row.addView(miniBtn("📈 看趋势", BLUE, new View.OnClickListener() {
            @Override public void onClick(View v) { openTrend(sym, nm); } }));
        return row;
    }

    private Button miniBtn(String label, String color, View.OnClickListener cb) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 10);
        b.setTextColor(Color.parseColor(color));
        b.setBackground(createRoundBg(Color.parseColor("#1b2b47"), dp(6)));
        b.setPadding(dp(4), dp(2), dp(4), dp(2));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(30), 1);
        lp.leftMargin = dp(3);
        b.setLayoutParams(lp);
        b.setOnClickListener(cb);
        return b;
    }

    // ---------------- 一键评估 ----------------
    private void quickEval(final String sym, final String nm, final String dir) {
        final String dirCn = "long".equals(dir) ? "做多" : "做空";
        Toast.makeText(this, "正在评估 " + nm + " " + dirCn + "...", Toast.LENGTH_SHORT).show();
        new Thread(new Runnable() {
            @Override public void run() {
                final String json = httpGet(API_BASE + "/api/quick-eval?symbol="
                        + urlEnc(sym) + "&direction=" + dir + "&name=" + urlEnc(nm)
                        + "&sharecode=" + SHARE);
                main.post(new Runnable() {
                    @Override public void run() { showEval(sym, nm, dir, dirCn, json); }
                });
            }
        }).start();
    }

    private void showEval(final String sym, final String nm, final String dir,
                          final String dirCn, String json) {
        closePanel();
        if (wm == null) return;
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackground(createRoundBg(Color.parseColor(BG), dp(12)));
        root.setPadding(dp(12), dp(10), dp(12), dp(10));
        root.setElevation(dp(10));
        int w = Math.min(wm.getDefaultDisplay().getWidth() - dp(24), dp(340));
        root.addView(tv("⚡ " + nm + " " + sym + " · " + dirCn + "评估", 13, TEXT, true));

        JSONObject o = null;
        try { o = new JSONObject(json == null ? "{}" : json); } catch (Exception ignore) {}
        if (o == null || !o.optBoolean("available", false)) {
            String reason = o == null ? "网络请求失败，请重试" : o.optString("reason", "评估暂不可用");
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            p.topMargin = dp(10);
            TextView err = tv(reason, 11, SUB, false);
            err.setLayoutParams(p);
            root.addView(err);
        } else {
            double score = o.optDouble("score", 0);
            String verdict = o.optString("verdict_cn", "");
            String risk = o.optString("risk", "");
            boolean good = score >= 65;
            String color = good ? (dir.equals("long") ? UP : DOWN) : "#fbbf24";
            LinearLayout scoreRow = new LinearLayout(this);
            scoreRow.setOrientation(LinearLayout.HORIZONTAL);
            scoreRow.setGravity(Gravity.CENTER_VERTICAL);
            LinearLayout.LayoutParams srp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            srp.topMargin = dp(8);
            scoreRow.setLayoutParams(srp);
            TextView sc = tv(String.format(Locale.CHINA, "%.1f", score), 26, color, true);
            scoreRow.addView(sc);
            TextView vd = tv("  " + verdict + (risk.isEmpty() ? "" : " · 风险" + risk), 11, TEXT, true);
            vd.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            scoreRow.addView(vd);
            root.addView(scoreRow);

            String lines = String.format(Locale.CHINA,
                    "现价 %s · %s\n入场 %s · 证伪 %s · 目标1 %s\n盈亏比 %s · 最强维度 %s",
                    fmt(o.opt("price")), o.optString("time", ""),
                    fmt(o.opt("entry")), fmt(o.opt("stop")), fmt(o.opt("target1")),
                    fmt(o.opt("rr")), o.optString("strongest_dim", "—"));
            TextView body = tv(lines, 10.5f, SUB, false);
            body.setLineSpacing(dp(3), 1);
            LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            bp.topMargin = dp(8);
            body.setLayoutParams(bp);
            root.addView(body);
        }

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams btp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        btp.topMargin = dp(10);
        btns.setLayoutParams(btp);
        btns.addView(miniBtn("📈 进 App 看详情", BLUE, new View.OnClickListener() {
            @Override public void onClick(View v) { openTrend(sym, nm); } }));
        btns.addView(miniBtn("返回", SUB, new View.OnClickListener() {
            @Override public void onClick(View v) { closePanel(); showPanel(); } }));
        root.addView(btns);

        TextView foot = tv("历史数据体检，非涨跌预测，不构成投资建议；不涉及自动下单", 9, SUB, false);
        LinearLayout.LayoutParams fLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        fLp.topMargin = dp(7);
        foot.setLayoutParams(fLp);
        root.addView(foot);

        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                w, WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        lp.x = Math.max(dp(8), Math.min(ballLp.x - dp(120), wm.getDefaultDisplay().getWidth() - w - dp(8)));
        lp.y = Math.max(dp(8), ballLp.y - dp(30));
        panel = root;
        try { wm.addView(panel, lp); } catch (Exception e) { panel = null; }
    }

    /** 拉起本 App 走势分析页并直达指定品种 */
    private void openTrend(String sym, String nm) {
        closePanel();
        Intent it = new Intent(this, MainActivity.class);
        it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        it.putExtra("tab", "analysis");
        it.putExtra("symbol", sym);
        it.putExtra("name", nm);
        startActivity(it);
    }

    // ---------------- 工具 ----------------
    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        // 由悬浮球点开时实时识别，避免频繁读屏影响性能
    }

    @Override
    public void onInterrupt() {}

    @Override
    public void onDestroy() {
        closePanel();
        if (ball != null && wm != null) {
            try { wm.removeView(ball); } catch (Exception ignore) {}
            ball = null;
        }
        setEnabled(this, false);
        super.onDestroy();
    }

    private static String httpGet(String u) {
        HttpURLConnection conn = null;
        try {
            URL url = new URL(u);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(20000);
            conn.setDoInput(true);
            if (conn.getResponseCode() != 200) return null;
            BufferedReader br = new BufferedReader(new InputStreamReader(
                    conn.getInputStream(), StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) sb.append(line);
            br.close();
            return sb.toString();
        } catch (Exception e) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private static String urlEnc(String s) {
        try { return URLEncoder.encode(s == null ? "" : s, "UTF-8"); }
        catch (Exception e) { return ""; }
    }

    private static String fmt(Object o) {
        if (o == null || "null".equals(String.valueOf(o))) return "—";
        try { return String.format(Locale.CHINA, "%.2f", Double.parseDouble(String.valueOf(o))); }
        catch (Exception e) { return String.valueOf(o); }
    }

    private TextView tv(String text, float sp, String color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(TypedValue.COMPLEX_UNIT_DIP, sp);
        t.setTextColor(Color.parseColor(color));
        if (bold) t.setTypeface(null, Typeface.BOLD);
        return t;
    }

    private static android.graphics.drawable.GradientDrawable createRoundBg(int color, int radius) {
        android.graphics.drawable.GradientDrawable d = new android.graphics.drawable.GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(radius);
        d.setStroke(1, Color.parseColor(BORDER));
        return d;
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }
}
