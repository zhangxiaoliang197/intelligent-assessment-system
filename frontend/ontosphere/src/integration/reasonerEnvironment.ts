export const embedded = new URLSearchParams(globalThis.location?.search).has('assessment');
export const koncludeAvailable = globalThis.crossOriginIsolated && typeof SharedArrayBuffer === 'function';
export const useRuleReasoner = embedded && !koncludeAvailable;

export function assessmentReasoningOptions(backend: 'konclude' | 'n3', rulesets: string[] = []) {
  return useRuleReasoner
    ? { reasonerBackend: 'n3' as const, rulesets: rulesets.length ? rulesets : ['best-practice.n3', 'owl-rl.n3'] }
    : { reasonerBackend: backend, rulesets };
}
