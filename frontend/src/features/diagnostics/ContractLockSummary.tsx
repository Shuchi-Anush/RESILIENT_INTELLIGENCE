interface Props {
  corpus_id: string | null;
  corpus_root: string | null;
  contract_version: string | null;
  extractor_version: string | null;
}

function Field({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="flex gap-2">
      <dt className="w-36 shrink-0 text-xs font-medium text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className={value ? 'font-mono text-xs text-slate-700 dark:text-slate-200 break-all' : 'text-xs italic text-slate-400'}>
        {value ?? 'Unbound'}
      </dd>
    </div>
  );
}

export default function ContractLockSummary({ corpus_id, corpus_root, contract_version }: Props) {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-800/50">
      <p className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Contract Lock</p>
      <dl className="space-y-1.5">
        <Field label="Corpus ID" value={corpus_id} />
        <Field label="Corpus root" value={corpus_root} />
        <Field label="Contract version" value={contract_version} />
      </dl>
    </div>
  );
}
