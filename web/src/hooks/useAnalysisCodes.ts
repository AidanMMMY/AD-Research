import { useSearchParams } from 'react-router-dom';

export function analysisCodes(raw: string | null) {
  const codes = (raw || '').split(',').map(code => code.trim().toUpperCase());
  return [...new Set(codes.filter(code => /^[A-Z0-9^][A-Z0-9._^-]{0,31}$/.test(code)))].slice(0, 20);
}

/** Keep the full handoff intact until the user explicitly edits a selection.
 * No allocations, queries or private research notes are copied. */
export function useAnalysisCodes(limit: number, eligible?: Set<string>) {
  const [params, setParams] = useSearchParams();
  const input = analysisCodes(params.get('codes'));
  const codes = input.filter(code => !eligible || eligible.has(code)).slice(0, limit);
  const excluded = input.filter(code => !codes.includes(code));
  function setCodes(next: string[]) {
    const search = new URLSearchParams(params);
    if (next.length) search.set('codes', next.join(','));
    else search.delete('codes');
    setParams(search, {replace:true});
  }
  return {codes, setCodes, excluded};
}
