// Spark-authored drills are named `spark-<slug>`; their scheduled jobs are named from the drill id.
export const SPARK_DRILL_ID = /^spark-[a-z0-9]+(?:-[a-z0-9]+)*$/;

export const sparkDrillJobName = (drillId: string): string => `spark-drill-${drillId}`;
