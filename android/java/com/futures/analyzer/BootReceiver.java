package com.futures.analyzer;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 重启 / 更新 / 调整系统时间或时区后，按已保存的规划重排提醒 */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null) return;
        try {
            PlanAlarmScheduler.scheduleAll(context);
        } catch (Exception ignore) {
        }
        // 重启/更新后恢复信号定时轮询（若用户已开启）
        try {
            SignalPollScheduler.schedule(context);
        } catch (Exception ignore) {
        }
    }
}
