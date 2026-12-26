import { redirect } from 'next/navigation';

export default async function DependenciesRedirectPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const qs = await searchParams;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(qs)) {
    if (typeof v === 'string' && v) params.set(k, v);
  }
  const suffix = params.toString();
  redirect(suffix ? `/knowledge?${suffix}` : '/knowledge');
}
