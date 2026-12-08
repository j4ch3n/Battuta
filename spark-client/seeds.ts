export interface CuriositySeed {
  id: string;
  topic: string;
  notes: string;
  interest_level: number;
  ignore_count: number;
  probe_result_discarded_count: number;
  explored_angles: string[];
  pending_annealing: boolean;
  status: "active" | "retired";
  last_mentioned_at: string;
  last_probed_at: string | null;
  last_delivered_at: string | null;
}

async function request<T>(path: string, body?: object, singular = false): Promise<T> {
  const url = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_SECRET_KEY;
  if (!url || !key) throw new Error("Supabase credentials are required");
  let response: Response;
  try {
    response = await fetch(`${url}/rest/v1/${path}`, {
      method: body ? "POST" : "GET",
      headers: {
        apikey: key,
        authorization: `Bearer ${key}`,
        "content-type": "application/json",
        ...(singular ? { accept: "application/vnd.pgrst.object+json" } : {}),
      },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
  } catch {
    throw new Error("Curiosity seed request failed");
  }
  if (!response.ok) throw new Error("Curiosity seed request failed");
  if (response.status === 204) return undefined as T;
  try {
    return (await response.json()) as T;
  } catch {
    throw new Error("Curiosity seed request failed");
  }
}

export function listCuriositySeeds(): Promise<CuriositySeed[]> {
  return request("curiosity_seeds?select=*&order=last_mentioned_at.desc&limit=50");
}

export function maintainCuriositySeeds(): Promise<CuriositySeed[]> {
  return request("rpc/maintain_curiosity_seeds", {});
}

export function upsertOwnerMention(input: {
  topic: string;
  notes: string;
  matchedId?: string;
}): Promise<CuriositySeed> {
  return request(
    "rpc/upsert_owner_mention",
    {
      p_topic: input.topic,
      p_notes: input.notes,
      p_matched_id: input.matchedId ?? null,
    },
    true,
  );
}

export function recordProbe(input: {
  id: string;
  angle: string;
  result: "discarded" | "passed";
  expectedLastProbedAt: string | null;
}): Promise<boolean> {
  return request("rpc/record_curiosity_probe", {
    p_id: input.id,
    p_angle: input.angle,
    p_result: input.result,
    p_expected_last_probed_at: input.expectedLastProbedAt,
  });
}

export async function updateCuriositySeed(
  id: string,
  feedback: "engaged" | "retired",
): Promise<void> {
  await request("rpc/update_curiosity_seed", { p_id: id, p_feedback: feedback });
}

export async function clearPendingAnnealing(): Promise<void> {
  await request("rpc/clear_pending_annealing", {});
}
