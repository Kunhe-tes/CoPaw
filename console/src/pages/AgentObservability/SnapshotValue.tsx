import { useState, type ReactNode } from "react";
import { Button } from "antd";
import { asRecord } from "./snapshotValueTypes";
import styles from "./snapshotViewer.module.less";

const PREVIEW_ROWS = 10;

function typeOf(value: unknown) {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value;
}

export function SnapshotSection({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  const [mount, setMount] = useState(false);
  return (
    <details
      className={styles.disclosure}
      onToggle={(event) => {
        if (event.currentTarget.open) setMount(true);
      }}
    >
      <summary>{label}</summary>
      {mount && <div className={styles.section}>{children}</div>}
    </details>
  );
}

function FieldValue({ value }: { value: unknown }) {
  if (Array.isArray(value))
    return (
      <SnapshotSection label={`数组 · ${value.length} 项`}>
        <SnapshotValue value={value} />
      </SnapshotSection>
    );
  const record = asRecord(value);
  if (record)
    return (
      <SnapshotSection label={`对象 · ${Object.keys(record).length} 个字段`}>
        <SnapshotValue value={value} />
      </SnapshotSection>
    );
  if (
    typeof value === "string" &&
    (value.length > 160 || value.includes("\n"))
  ) {
    return (
      <SnapshotSection label={`${value.slice(0, 72)}…`}>
        <SnapshotValue value={value} />
      </SnapshotSection>
    );
  }
  return <code>{value === "" ? '""' : String(value)}</code>;
}

function Rows({ values }: { values: unknown[] }) {
  const [limit, setLimit] = useState(PREVIEW_ROWS);
  const visible = values.slice(0, limit);
  const first = asRecord(values[0]);
  const fields = first ? Object.keys(first) : [];
  const table =
    fields.length > 0 &&
    fields.length <= 12 &&
    values.every((item) => {
      const row = asRecord(item);
      return (
        row &&
        Object.keys(row).length === fields.length &&
        fields.every((field) =>
          Object.prototype.hasOwnProperty.call(row, field),
        )
      );
    });
  if (!values.length) return <p className={styles.state}>空数组</p>;
  return (
    <>
      {table ? (
        <div
          className={styles.tableScroll}
          tabIndex={0}
          role="region"
          aria-label="记录表格"
        >
          <table>
            <thead>
              <tr>
                {fields.map((field) => (
                  <th key={field} scope="col">
                    {field}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visible.map((item, index) => (
                <tr key={index}>
                  {fields.map((field) => (
                    <td key={field}>
                      <FieldValue value={asRecord(item)?.[field]} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className={styles.stack}>
          {visible.map((item, index) => (
            <SnapshotSection
              key={index}
              label={`第 ${index + 1} 项 · ${typeOf(item)}`}
            >
              <SnapshotValue value={item} />
            </SnapshotSection>
          ))}
        </div>
      )}
      <div className={styles.toolbar}>
        <span>
          已显示 {visible.length} / {values.length} 项
        </span>
        {visible.length < values.length && (
          <Button
            size="small"
            onClick={() => setLimit((n) => n + PREVIEW_ROWS)}
          >
            显示更多
          </Button>
        )}
      </div>
    </>
  );
}

export default function SnapshotValue({
  value,
  parameters = false,
}: {
  value: unknown;
  parameters?: boolean;
}) {
  if (value === undefined) return <p className={styles.state}>快照没有正文</p>;
  if (Array.isArray(value)) return <Rows values={value} />;
  const record = asRecord(value);
  if (record) {
    const entries = Object.entries(record);
    if (!entries.length) return <p className={styles.state}>空对象</p>;
    return (
      <div
        className={styles.tableScroll}
        tabIndex={0}
        role="region"
        aria-label={parameters ? "参数表" : "字段表"}
      >
        <table>
          <thead>
            <tr>
              <th scope="col">{parameters ? "参数" : "字段"}</th>
              {parameters && <th scope="col">类型</th>}
              <th scope="col">值</th>
            </tr>
          </thead>
          <tbody>
            {entries.map(([key, entry]) => (
              <tr key={key}>
                <th scope="row">{key}</th>
                {parameters && (
                  <td>
                    <code>{typeOf(entry)}</code>
                  </td>
                )}
                <td>
                  <FieldValue value={entry} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <pre className={styles.wrapped}>{value === "" ? '""' : String(value)}</pre>
  );
}
