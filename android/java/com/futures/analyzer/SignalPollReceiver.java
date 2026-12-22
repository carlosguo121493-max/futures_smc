package com.futures.analyzer;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Handler;

/** 定时轮询到点：后台拉取信号台账并对比快照，状态变化则通知 */
public class SignalPollReceiver extends BroadcastReceiver {

    static final String ACTION_POLL = "com.futures.analyzer.ACTION_SIGNAL_POLL";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        if (!ACTION_POLL.equals(intent.getAction())) return;
        // 用 goAsync 让广播在子线程完成网络请求后再结束，避免 onReceive 超时被杀
        final PendingResult pr = goAsync();
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String json = SignalPollScheduler.fetchRecent();
                    if (json != null) SignalNotifier.checkAndNotify(context, json);
                } catch (Exception ignore) {
                } finally {
                    // 排下一次轮询
                    try { SignalPollScheduler.schedule(context); } catch (Exception ignore) {}
                    try { pr.finish(); } catch (Exception ignore) {}
                }
            }
        }, "signal-poll").start();
    }
}
