import type { ShotRecovery } from "@/lib/shot-recovery";
import styles from "./RecoveryBar.module.css";

export function RecoveryBar({ row }: { row: Pick<ShotRecovery, "correct" | "confused" | "missed"> }) {
  return <span aria-hidden="true" className={styles.bar}>
    <span className={styles.right} style={{ flex: row.correct }} />
    <span className={styles.wrong} style={{ flex: row.confused }} />
    <span className={styles.missed} style={{ flex: row.missed }} />
  </span>;
}

export function RecoveryLegend() {
  return <div className={styles.legend}>
    <span><i className={styles.right} />Correct</span>
    <span><i className={styles.wrong} />Wrong type</span>
    <span><i className={styles.missed} />Missed</span>
  </div>;
}
