import { useEffect, useState, type MouseEvent } from "react";
import { BellOutlined } from "@ant-design/icons";
import { Button, Flex, Popover, Tooltip } from "antd";
import { useHref } from "react-router-dom";
import {
  CHAT_NOTIFICATION_PERMISSION_PATH,
  CHAT_NOTIFICATION_POPUP_PARAM,
  getChatNotificationPermission,
} from "@/utils/chatReplyBrowserNotifications";

const REMINDER_HINT_DISMISSED_KEY = "swe.chatReplyReminderHintDismissed";

function shouldShowReminderHint() {
  try {
    return window.localStorage.getItem(REMINDER_HINT_DISMISSED_KEY) !== "1";
  } catch {
    return true;
  }
}

export default function ChatNotificationPermissionLink() {
  const href = useHref(CHAT_NOTIFICATION_PERMISSION_PATH);
  const [permission, setPermission] = useState(getChatNotificationPermission);
  const [showHint, setShowHint] = useState(shouldShowReminderHint);

  useEffect(() => {
    const refresh = () => setPermission(getChatNotificationPermission());
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  if (permission === "granted" || permission === "unavailable") return null;

  const dismissHint = () => {
    setShowHint(false);
    try {
      window.localStorage.setItem(REMINDER_HINT_DISMISSED_KEY, "1");
    } catch {
      // The hint can still be dismissed when browser storage is unavailable.
    }
  };

  const openPermissionPopup = (event: MouseEvent<HTMLElement>) => {
    if (showHint) dismissHint();
    if (
      window.self === window.top ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }

    const url = new URL(href, window.location.href);
    url.searchParams.set(CHAT_NOTIFICATION_POPUP_PARAM, "1");
    const popup = window.open("", "_blank", "popup,width=460,height=320");
    if (!popup) return;

    popup.opener = null;
    popup.location.replace(url.href);
    event.preventDefault();
  };

  const label =
    permission === "denied" && window.self === window.top
      ? "查看通知设置"
      : "开启回复提醒";

  return (
    <Popover
      open={showHint}
      trigger={[]}
      placement="bottom"
      arrow={{ pointAtCenter: true }}
      zIndex={1100}
      content={
        <Flex vertical gap={8}>
          <div>
            点击铃铛按钮开启回复提醒。
            <br />
            切到其他标签页，也能收到回复通知。
          </div>
          <Flex justify="end">
            <Button size="small" onClick={dismissHint}>
              知道了
            </Button>
          </Flex>
        </Flex>
      }
    >
      <Flex>
        <Tooltip
          title={showHint ? undefined : label}
          trigger={["hover", "focus"]}
        >
          <Button
            type="text"
            icon={<BellOutlined aria-hidden="true" />}
            aria-label={label}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            onClick={openPermissionPopup}
            onKeyDown={(event) => {
              if (event.key === "Escape" && showHint) dismissHint();
            }}
          />
        </Tooltip>
      </Flex>
    </Popover>
  );
}
