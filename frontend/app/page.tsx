'use client';

import Link from 'next/link';
import { ArrowUpRight, BarChart3, BookOpenCheck, FlaskConical, ShieldCheck, WalletCards } from 'lucide-react';

const workspaces = [
  { title: 'Chart terminal', detail: 'Explore historical candles, timeframes, and technical overlays.', href: '/dashboard', icon: BarChart3, tag: 'MARKETS' },
  { title: 'Strategy lab', detail: 'Build rule based systems from reusable indicator templates.', href: '/strategies', icon: BookOpenCheck, tag: 'RESEARCH' },
  { title: 'Backtest studio', detail: 'Replay a strategy over a selected historical period.', href: '/backtest', icon: FlaskConical, tag: 'SIMULATION' },
  { title: 'Paper portfolio', detail: 'Review simulated positions, orders, and account activity.', href: '/portfolio', icon: WalletCards, tag: 'PAPER' },
];

export default function HomePage() {
  return (
    <div className="mx-auto w-full max-w-[1440px] px-5 py-10 sm:px-8 lg:py-16">
      <section className="relative overflow-hidden rounded-2xl border border-[#293244] bg-[#111722] p-7 sm:p-11">
        <div className="pointer-events-none absolute -right-20 -top-32 h-96 w-96 rounded-full bg-blue-600/10 blur-3xl" />
        <div className="relative max-w-3xl">
          <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-emerald-500/20 bg-emerald-500/[0.07] px-3 py-1.5 text-[10px] font-bold uppercase tracking-[0.16em] text-emerald-300"><ShieldCheck className="h-3.5 w-3.5" /> Research environment · Simulated execution</div>
          <h1 className="text-3xl font-semibold leading-tight tracking-tight text-white sm:text-5xl">A focused workspace for<br className="hidden sm:block" /> systematic trading research.</h1>
          <p className="mt-4 max-w-2xl text-sm leading-6 text-gray-400 sm:text-base">Study NIFTY history, shape strategy rules, measure them against past data, then practice with virtual capital.</p>
          <div className="mt-7 flex flex-wrap gap-3">
            <Link href="/dashboard" className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-blue-950/40 transition hover:bg-blue-500">Open chart terminal <ArrowUpRight className="h-4 w-4" /></Link>
            <Link href="/strategies" className="rounded-lg border border-[#354054] bg-[#171e2a] px-5 py-3 text-sm font-semibold text-gray-200 transition hover:border-gray-500 hover:bg-[#1c2533]">Build a strategy</Link>
          </div>
        </div>
      </section>

      <section className="mt-10">
        <div className="mb-4 flex items-end justify-between"><div><h2 className="text-sm font-semibold text-white">Research workspaces</h2><p className="mt-1 text-xs text-gray-500">Choose where to continue</p></div><span className="text-[10px] font-medium uppercase tracking-wider text-gray-600">Algosphere</span></div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {workspaces.map(({ title, detail, href, icon: Icon, tag }) => (
            <Link key={href} href={href} className="group rounded-xl border border-[#252e3d] bg-[#11151d] p-5 transition hover:-translate-y-0.5 hover:border-blue-500/40 hover:bg-[#141b26]">
              <div className="flex items-center justify-between"><span className="flex h-10 w-10 items-center justify-center rounded-lg border border-blue-400/15 bg-blue-500/[0.08] text-blue-300"><Icon className="h-5 w-5" /></span><span className="text-[9px] font-bold tracking-[0.15em] text-gray-600">{tag}</span></div>
              <h3 className="mt-5 text-sm font-semibold text-gray-100">{title}</h3><p className="mt-1.5 min-h-10 text-xs leading-5 text-gray-500">{detail}</p>
              <div className="mt-4 flex items-center gap-1 text-xs font-semibold text-blue-300">Open workspace <ArrowUpRight className="h-3.5 w-3.5 transition group-hover:translate-x-0.5 group-hover:-translate-y-0.5" /></div>
            </Link>
          ))}
        </div>
      </section>
      <p className="mt-9 text-center text-[10px] text-gray-600">Market research and paper trading only. No live broker orders are sent.</p>
    </div>
  );
}
