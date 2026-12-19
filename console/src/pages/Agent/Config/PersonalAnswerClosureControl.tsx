import type {
  PersonalAnswerClosureAssessment,
  PersonalAnswerClosurePreference,
} from "@/api/types/personalConfig";
import styles from "./index.module.less";
import { getPersonalAnswerClosureSummary } from "./personalAnswerClosureSummary";

interface PersonalAnswerClosureControlProps {
  assessment: PersonalAnswerClosureAssessment | null;
  preference: PersonalAnswerClosurePreference;
  loading: boolean;
  saving: boolean;
  error: string | null;
  onPreferenceChange: (value: PersonalAnswerClosurePreference) => void;
  onSave: () => void;
  onRetry: () => void;
}

const labels: Record<PersonalAnswerClosurePreference, string> = {
  inherit: "继承系统设置",
  on: "开启",
  off: "关闭",
};

export function PersonalAnswerClosureControl({
  assessment,
  preference,
  loading,
  saving,
  error,
  onPreferenceChange,
  onSave,
  onRetry,
}: PersonalAnswerClosureControlProps) {
  return (
    <section
      className={styles.personalAnswerControl}
      aria-labelledby="personal-answer-title"
    >
      <h3 id="personal-answer-title">回答闭环判定</h3>
      <p>{getPersonalAnswerClosureSummary(assessment, loading)}</p>
      <p className={styles.drawerDescription}>
        个人设置仅影响本人开始的新 Answer Turn，当前回答会沿用开始时的设置。
      </p>
      {loading ? <p role="status">正在加载个人设置…</p> : null}
      {!loading && error && !assessment ? (
        <div role="alert">
          <span>{error}</span>
          <button type="button" onClick={onRetry}>
            重试加载
          </button>
        </div>
      ) : null}
      <fieldset disabled={loading || saving || !assessment}>
        <legend>个人选择</legend>
        {(["inherit", "on", "off"] as const).map((value) => (
          <label key={value} className={styles.personalAnswerChoice}>
            <input
              type="radio"
              name="personal-answer-closure"
              value={value}
              checked={preference === value}
              onChange={() => onPreferenceChange(value)}
            />
            {labels[value]}
          </label>
        ))}
      </fieldset>
      {error && assessment ? <p role="alert">{error}</p> : null}
      <button
        type="button"
        className={styles.personalAnswerSave}
        disabled={loading || !assessment}
        aria-disabled={saving}
        onClick={(event) => {
          if (saving) return;
          // Pointer activation may leave focus on a radio disabled during save.
          event.currentTarget.focus();
          onSave();
        }}
      >
        {saving ? "保存中…" : "保存个人设置"}
      </button>
    </section>
  );
}
