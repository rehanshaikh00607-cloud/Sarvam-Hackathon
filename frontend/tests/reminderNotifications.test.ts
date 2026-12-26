import assert from "node:assert/strict";
import test from "node:test";
import {
  dispatchDueReminderNotifications,
  getNotificationSupportState,
  type NotificationCtorLike,
  requestReminderNotificationPermission,
  startDueReminderPolling,
} from "../src/utils/reminderNotifications.ts";

test("Notification API unavailable returns unsupported and dispatches 0 notifications without crashing", async () => {
  assert.equal(getNotificationSupportState(undefined), "unsupported");
  assert.equal(
    await requestReminderNotificationPermission(undefined),
    "unsupported"
  );
  const notifiedIds = new Set<number>();
  const count = dispatchDueReminderNotifications({
    dueReminders: [{ id: 1, title: "Call Rahul", remind_at_utc: "2026-12-25T10:00:00+00:00" }],
    notifiedIds,
    notificationCtor: undefined,
    permission: "unsupported",
  });
  assert.equal(count, 0);
  assert.equal(notifiedIds.size, 0);
});

test("Permission denied dispatches 0 browser notifications while leaving due list intact for in-app fallback", async () => {
  let constructed = 0;
  let requested = 0;
  class MockDeniedNotification {
    static permission: "denied" = "denied";
    static async requestPermission() {
      requested += 1;
      return "denied" as const;
    }
    constructor() {
      constructed += 1;
    }
  }

  const ctor = MockDeniedNotification as unknown as NotificationCtorLike;
  assert.equal(getNotificationSupportState(ctor), "denied");
  const perm = await requestReminderNotificationPermission(ctor);
  assert.equal(requested, 1);
  assert.equal(perm, "denied");

  const due = [{ id: 2, title: "Submit demo", remind_at_utc: "2026-12-25T10:00:00+00:00" }];
  const count = dispatchDueReminderNotifications({
    dueReminders: due,
    notifiedIds: new Set<number>(),
    notificationCtor: ctor,
    permission: perm,
  });
  assert.equal(count, 0);
  assert.equal(constructed, 0);
  assert.equal(due.length, 1);
});

test("Permission granted dispatches notifications once per reminder and prevents duplicates", () => {
  const fired: Array<{ title: string; body?: string; tag?: string }> = [];
  class MockGrantedNotification {
    static permission: "granted" = "granted";
    constructor(title: string, options?: { body?: string; tag?: string }) {
      fired.push({ title, body: options?.body, tag: options?.tag });
    }
  }

  const ctor = MockGrantedNotification as unknown as NotificationCtorLike;
  const notifiedIds = new Set<number>();
  const due = [
    {
      id: 10,
      title: "Finish project",
      description: "Final check",
      remind_at_utc: "2026-12-25T10:00:00+00:00",
    },
  ];

  const first = dispatchDueReminderNotifications({
    dueReminders: due,
    notifiedIds,
    notificationCtor: ctor,
    permission: "granted",
  });
  const second = dispatchDueReminderNotifications({
    dueReminders: due,
    notifiedIds,
    notificationCtor: ctor,
    permission: "granted",
  });

  assert.equal(first, 1);
  assert.equal(second, 0);
  assert.equal(fired.length, 1);
  assert.equal(fired[0].title, "Reminder: Finish project");
  assert.equal(fired[0].tag, "doit-reminder-10");
});

test("Polling sets up interval and cleans up on unmount", () => {
  let activeTimerId: number | null = null;
  let clearedTimerId: number | null = null;
  let pollCalls = 0;

  const stop = startDueReminderPolling({
    intervalMs: 30000,
    onPoll: () => {
      pollCalls += 1;
    },
    setIntervalFn: (_fn, _ms) => {
      activeTimerId = 12345;
      return activeTimerId;
    },
    clearIntervalFn: (id) => {
      clearedTimerId = id;
    },
  });

  assert.equal(activeTimerId, 12345);
  assert.equal(pollCalls, 0);
  stop();
  assert.equal(clearedTimerId, 12345);
});
