export type NotificationSupportState =
  | "default"
  | "granted"
  | "denied"
  | "unsupported";

export interface DueReminderLike {
  id: number;
  title: string;
  description?: string | null;
  remind_at_utc: string;
}

export interface NotificationCtorLike {
  new (title: string, options?: { body?: string; tag?: string }): unknown;
  permission: "default" | "granted" | "denied";
  requestPermission?: () => Promise<"default" | "granted" | "denied">;
}

export function getNotificationSupportState(
  notificationCtor: NotificationCtorLike | undefined
): NotificationSupportState {
  if (!notificationCtor) return "unsupported";
  return notificationCtor.permission || "default";
}

export async function requestReminderNotificationPermission(
  notificationCtor: NotificationCtorLike | undefined
): Promise<NotificationSupportState> {
  if (!notificationCtor || typeof notificationCtor.requestPermission !== "function") {
    return "unsupported";
  }
  try {
    return await notificationCtor.requestPermission();
  } catch {
    return notificationCtor.permission || "denied";
  }
}

export function dispatchDueReminderNotifications(params: {
  dueReminders: DueReminderLike[];
  notifiedIds: Set<number>;
  notificationCtor: NotificationCtorLike | undefined;
  permission: NotificationSupportState;
}): number {
  const { dueReminders, notifiedIds, notificationCtor, permission } = params;
  if (!notificationCtor || permission !== "granted") {
    return 0;
  }

  let sentCount = 0;
  for (const rem of dueReminders) {
    if (notifiedIds.has(rem.id)) continue;
    notifiedIds.add(rem.id);
    new notificationCtor(`Reminder: ${rem.title}`, {
      body: rem.description || "Due now",
      tag: `doit-reminder-${rem.id}`,
    });
    sentCount += 1;
  }
  return sentCount;
}

export function startDueReminderPolling(params: {
  onPoll: () => void | Promise<void>;
  intervalMs?: number;
  setIntervalFn?: (fn: () => void, ms: number) => number;
  clearIntervalFn?: (id: number) => void;
}): () => void {
  const intervalMs = params.intervalMs ?? 30000;
  const setFn = params.setIntervalFn ?? globalThis.setInterval.bind(globalThis);
  const clearFn =
    params.clearIntervalFn ?? globalThis.clearInterval.bind(globalThis);

  const timerId = setFn(() => {
    void params.onPoll();
  }, intervalMs);

  return () => {
    clearFn(timerId);
  };
}
