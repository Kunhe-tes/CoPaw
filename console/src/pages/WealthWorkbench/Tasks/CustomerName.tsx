import {
  memo,
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { Tooltip } from "antd";
import type { CustomerNameCache } from "./customerNameCache";
import styles from "./CustomerName.module.less";
import type { Customer } from "../types";

const OPEN_DELAY_MS = 400;

type CustomerNameProps = Pick<Customer, "custUid" | "name"> & {
  cache: CustomerNameCache;
  dismissActive: MutableRefObject<(() => void) | null>;
};

export const CustomerName = memo(function CustomerName({
  cache,
  dismissActive,
  custUid,
  name,
}: CustomerNameProps) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState<string | null>(null);

  const timer = useRef<number>();

  const dismiss = useCallback(() => {
    if (dismissActive.current !== dismiss) return;
    dismissActive.current = null;
    window.clearTimeout(timer.current);
    setOpen(false);
    setTitle(null);
  }, [dismissActive]);

  useEffect(() => dismiss, [dismiss]);

  function schedule() {
    // 鼠标移入后点击同一姓名会再触发 focus，共用第一次开始的等待时间。
    if (dismissActive.current === dismiss) return;
    dismissActive.current?.();
    dismissActive.current = dismiss;
    timer.current = window.setTimeout(() => {
      setTitle(cache.peek(custUid) ?? null);
      setOpen(true);
    }, OPEN_DELAY_MS);
  }

  useEffect(() => {
    if (!open) return;
    // 移开只停止当前气泡更新，其他行仍可复用正在进行的请求。
    let active = true;
    cache.lookup(custUid).then(
      (value) => {
        if (active) setTitle(value || "暂无真实姓名");
      },
      () => {
        if (active) setTitle("姓名查询失败，请重试");
      },
    );
    return () => {
      active = false;
    };
  }, [open, custUid, cache]);

  return (
    <Tooltip
      trigger={[]}
      destroyOnHidden
      fresh
      open={open}
      title={
        <span role="status">
          {title ?? (
            <>
              <span className={styles.loading} aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span className={styles.loadingText}>查询中…</span>
            </>
          )}
        </span>
      }
    >
      <span
        tabIndex={0}
        onMouseEnter={schedule}
        onMouseLeave={dismiss}
        onFocus={schedule}
        onBlur={dismiss}
      >
        {name}
      </span>
    </Tooltip>
  );
});
