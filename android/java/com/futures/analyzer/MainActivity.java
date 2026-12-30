package com.futures.analyzer;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

public class MainActivity extends Activity {

    private static final String START_URL =
            "https://ab61eefeef900ebc6.app.workbuddy.host/?sharecode=O252TOSNZD";
    private static final int REQ_FILE = 1001;
    private static final int REQ_NOTIF = 1002;

    private WebView webView;
    private ValueCallback<Uri[]> fileCallback;
    private String pendingTab = null;
    private String pendingSymbol = null;
    private String pendingName = null;
    private boolean loaded = false;
    private boolean notifAsked = false;

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        int bg = Color.parseColor("#0b1220");
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(bg);

        webView = new WebView(this);
        webView.setBackgroundColor(bg);
        webView.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(webView);
        setContentView(root);

        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        // 每次启动都取最新页面, 避免缓存旧 index.html 导致浮窗/底部导航等更新不生效
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        webView.clearCache(true);
        s.setUserAgentString(s.getUserAgentString() + " FuturesPlannerAndroid/1.6");

        webView.addJavascriptInterface(new PlanBridge(), "AndroidPlan");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                loaded = true;
                syncFromWeb();
                applyPendingTab();
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileCallback != null) {
                    fileCallback.onReceiveValue(null);
                }
                fileCallback = callback;
                try {
                    Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    startActivityForResult(Intent.createChooser(i, "选择文件"), REQ_FILE);
                    return true;
                } catch (Exception e) {
                    fileCallback = null;
                    return false;
                }
            }
        });

        handleIntent(getIntent());
        // 追加时间戳, 强制网关/浏览器返回最新首页(带 sharecode, 不影响鉴权)
        String url = START_URL + (START_URL.contains("?") ? "&" : "?") + "_t=" + System.currentTimeMillis();
        // 无障碍服务已开启则同步一次状态
        if (FloatingAssistService.isEnabled(this)) {
            // 服务连接时会在 onServiceConnected 里置位，这里仅作保险
        }
        webView.loadUrl(url);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
        if (loaded) {
            syncFromWeb();
            applyPendingTab();
        }
    }

    private void handleIntent(Intent intent) {
        if (intent == null) return;
        String tab = intent.getStringExtra("tab");
        if (tab != null) pendingTab = tab;
        String sym = intent.getStringExtra("symbol");
        if (sym != null) {
            pendingSymbol = sym;
            pendingName = intent.getStringExtra("name");
        }
    }

    private void applyPendingTab() {
        if (webView == null) return;
        final String tab = pendingTab;
        final String sym = pendingSymbol;
        final String nm = pendingName;
        pendingTab = null;
        pendingSymbol = null;
        pendingName = null;
        if (tab == null && sym == null) return;
        String js = "(function(){try{"
                + (tab != null ? "var b=document.querySelector('[data-tab=\"" + tab
                        + "\"]');if(b){b.click();window.scrollTo(0,0);}" : "")
                + (sym != null ? "if(typeof jumpToVarietyMain==='function'){jumpToVarietyMain("
                        + jsStr(sym) + "," + jsStr(nm == null ? sym : nm) + ");}" : "")
                + "}catch(e){}})()";
        webView.evaluateJavascript(js, null);
    }

    private static String jsStr(String s) {
        if (s == null) return "''";
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'")
                .replace("\n", "\\n").replace("\r", "\\r") + "'";
    }

    /** 把网页里的明日规划与明日推荐同步给原生侧，用于刷新桌面卡片
     *  直接复用页面里的同步函数，保证闹铃时刻(alarms)等派生字段逻辑只有一处 */
    private void syncFromWeb() {
        if (webView == null) return;
        String js = "(function(){try{"
                + "if(typeof _planSyncNative==='function'){_planSyncNative();}"
                + "if(typeof _recSyncNative==='function'){_recSyncNative();}"
                + "}catch(e){}})()";
        webView.evaluateJavascript(js, null);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (loaded) syncFromWeb();
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE) {
            if (fileCallback != null) {
                Uri[] result = null;
                if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                    result = new Uri[]{data.getData()};
                }
                fileCallback.onReceiveValue(result);
                fileCallback = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            try {
                webView.destroy();
            } catch (Exception ignore) {
            }
            webView = null;
        }
        super.onDestroy();
    }

    private void maybeRequestNotifPermission() {
        if (Build.VERSION.SDK_INT < 33 || notifAsked) return;
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED) return;
        notifAsked = true;
        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
    }

    public class PlanBridge {
        @JavascriptInterface
        public void syncPlan(String json) {
            PlanWidgetProvider.savePlan(MainActivity.this, json);
            // 按最新规划重排 App 内置提醒（每个时段前 10 分钟通知），并同步桌面「闹铃规划」卡片
            PlanAlarmScheduler.scheduleAll(MainActivity.this, json);
            boolean hasPlan = json != null && !json.trim().isEmpty() && !"[]".equals(json.trim());
            if (hasPlan) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        maybeRequestNotifPermission();
                    }
                });
            }
        }

        /** 面板展示用：ok / no_notif / inexact */
        @JavascriptInterface
        public String reminderStatus() {
            if (Build.VERSION.SDK_INT >= 33
                    && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED) {
                return "no_notif";
            }
            if (Build.VERSION.SDK_INT >= 31) {
                AlarmManager am = (AlarmManager) getSystemService(ALARM_SERVICE);
                if (am != null && !am.canScheduleExactAlarms()) return "inexact";
            }
            return "ok";
        }

        /** 引导用户去系统里开启通知 / 精确闹钟权限 */
        @JavascriptInterface
        public void openReminderSettings() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        if (Build.VERSION.SDK_INT >= 33
                                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                                != PackageManager.PERMISSION_GRANTED) {
                            Intent i = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                            i.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
                            startActivity(i);
                            return;
                        }
                        if (Build.VERSION.SDK_INT >= 31) {
                            AlarmManager am = (AlarmManager) getSystemService(ALARM_SERVICE);
                            if (am != null && !am.canScheduleExactAlarms()) {
                                Intent i = new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM);
                                i.setData(Uri.parse("package:" + getPackageName()));
                                startActivity(i);
                                return;
                            }
                        }
                        Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                        i.setData(Uri.parse("package:" + getPackageName()));
                        startActivity(i);
                    } catch (Exception e) {
                        toast("请到系统设置 → 应用 → 期货复盘 → 通知 中开启");
                    }
                }
            });
        }

        @JavascriptInterface
        public void syncRecommend(String json) {
            RecommendWidgetProvider.saveRecommend(MainActivity.this, json);
        }

        /** 方案A：网页加载信号台账后把 recent 传给原生，对比快照，状态变化则通知 */
        @JavascriptInterface
        public void checkSignalChanges(String recentJson) {
            try {
                SignalNotifier.checkAndNotify(MainActivity.this, recentJson);
            } catch (Exception ignore) {}
        }

        /** 方案B：开启/关闭信号定时轮询 */
        @JavascriptInterface
        public void setSignalPoll(boolean enabled) {
            try {
                SignalPollScheduler.setEnabled(MainActivity.this, enabled);
            } catch (Exception ignore) {}
        }

        /** 方案B：查询信号定时轮询是否已开启 */
        @JavascriptInterface
        public boolean getSignalPoll() {
            try {
                return SignalPollScheduler.isEnabled(MainActivity.this);
            } catch (Exception e) {
                return false;
            }
        }

        /** 网页同步自选清单给悬浮辅助服务 */
        @JavascriptInterface
        public void syncWatchlist(String json) {
            FloatingAssistService.saveWatchlist(MainActivity.this, json);
        }

        /** 悬浮辅助内加入的自选条目，网页拉取后合并回 localStorage */
        @JavascriptInterface
        public String takePendingWatch() {
            return FloatingAssistService.takePendingWatch(MainActivity.this);
        }

        /** 网页同步品种表给悬浮辅助服务(做界面文字识别) */
        @JavascriptInterface
        public void syncVarieties(String json) {
            FloatingAssistService.saveVarieties(MainActivity.this, json);
        }

        /** 悬浮辅助是否已开启 */
        @JavascriptInterface
        public boolean getAssistEnabled() {
            return FloatingAssistService.isEnabled(MainActivity.this);
        }

        /** 引导用户去系统无障碍设置开启/关闭「同花顺悬浮辅助」 */
        @JavascriptInterface
        public void openAssistSettings() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        Intent i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                        startActivity(i);
                    } catch (Exception e) {
                        toast("请到系统设置 → 无障碍 → 已安装服务 → 期货复盘 中开启");
                    }
                }
            });
        }

        /** 请求系统把指定小部件固定到桌面(OPPO 等机型小部件列表不显示时的兜底) */
        @JavascriptInterface
        public void pinWidget(final String which) {
            new Handler(Looper.getMainLooper()).post(new Runnable() {
                @Override
                public void run() {
                    try {
                        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
                            toast("请在桌面长按空白处 → 小部件中手动添加");
                            return;
                        }
                        AppWidgetManager mgr = AppWidgetManager.getInstance(MainActivity.this);
                        if (!mgr.isRequestPinAppWidgetSupported()) {
                            toast("当前桌面不支持一键添加，请在桌面长按 → 小部件中手动添加");
                            return;
                        }
                        ComponentName cn;
                        if ("recommend".equals(which)) {
                            cn = new ComponentName(MainActivity.this, RecommendWidgetProvider.class);
                            toast("请在弹出的确认框点「添加」，放置「明日推荐」卡片");
                        } else {
                            cn = new ComponentName(MainActivity.this, PlanWidgetProvider.class);
                            toast("请在弹出的确认框点「添加」，放置「闹铃规划」卡片");
                        }
                        mgr.requestPinAppWidget(cn, null, null);
                    } catch (Exception e) {
                        toast("添加失败，请在桌面长按 → 小部件中手动添加");
                    }
                }
            });
        }

        private void toast(String msg) {
            Toast.makeText(MainActivity.this, msg, Toast.LENGTH_LONG).show();
        }

    }
}
