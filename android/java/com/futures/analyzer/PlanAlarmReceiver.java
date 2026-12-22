package com.futures.analyzer;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 到点弹出 App 内置提醒，并把该条提醒排到明天同一时刻 */
public class PlanAlarmReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        if (!PlanAlarmScheduler.ACTION_REMIND.equals(intent.getAction())) return;
        PlanAlarmScheduler.showReminder(context, intent);
        PlanAlarmScheduler.rescheduleAfterFired(context, intent);
        // 提醒响过后: 若该规划的所有时段都已提醒完(或已过期), 自动从规划与桌面卡片移除
        if (PlanAlarmScheduler.pruneFinished(context)) {
            PlanWidgetProvider.updateAll(context);
        }
    }
}
