// Mirrors the topic_key generated column in supabase/migrations/20261208120000_curiosity_seeds.sql.
export function topicKey(topic: string): string {
  return topic
    .normalize("NFKC")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase()
    .replace(/[.,;:!?]+$/, "")
    .trim();
}
