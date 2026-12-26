import Link from 'next/link';
import './globals.css';
import NavBar from '@/components/ui/NavBar';
import ProjectRouteBoundary from '@/components/ui/ProjectRouteBoundary';
import { SourceDrawerProvider } from '@/components/ui/SourceDrawer';

export const metadata = {
  title: 'Resilient Intelligence — Temporal Evidence Graph',
  description:
    'Understand repository structure, trace source-grounded evidence to beliefs, and revalidate only what changed.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen flex flex-col">
        <a href="#ri-main-content" className="ri-skip-link">
          Skip to main content
        </a>
        <SourceDrawerProvider>
          <NavBar />
          <main
            id="ri-main-content"
            tabIndex={-1}
            className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8 focus:outline-none"
          >
            <ProjectRouteBoundary>{children}</ProjectRouteBoundary>
          </main>
          <footer className="border-t border-slate-900/[0.06] py-3.5 text-xs text-slate-500 dark:border-slate-100/[0.07] dark:text-slate-400">
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2 px-4 sm:px-6 lg:px-8">
              <span>Resilient Intelligence · Temporal Evidence Graph</span>
              <nav aria-label="Footer links" className="flex flex-wrap items-center gap-5">
                <Link href="/diagnostics" prefetch={false} className="hover:text-slate-900 hover:underline dark:hover:text-slate-100">
                  Diagnostics
                </Link>
                <Link href="/exports" prefetch={false} className="hover:text-slate-900 hover:underline dark:hover:text-slate-100">
                  Exports
                </Link>
                <Link href="/settings#licenses" prefetch={false} className="hover:text-slate-900 hover:underline dark:hover:text-slate-100">
                  About RI
                </Link>
              </nav>
            </div>
          </footer>
        </SourceDrawerProvider>
      </body>
    </html>
  );
}
