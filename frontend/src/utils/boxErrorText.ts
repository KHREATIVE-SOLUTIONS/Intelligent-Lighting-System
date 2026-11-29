/**
 * The box's own reason for refusing a request (FastAPI's `detail`, when it is
 * a sentence), or `fallback` when there is none: a network failure, or a
 * detail that is not text. A refused Identify says why in plain words
 * ("Blackout is on, …"), and that is what the operator should read.
 */
export function boxErrorText(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' && detail ? detail : fallback;
}
