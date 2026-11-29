'use client';

import React from 'react';
import Link from 'next/link';
import { 
  TrendingUp, BarChart2, Cpu, History, Wallet, ShieldAlert, 
  ArrowRight, CheckCircle, Database, Cloud, Zap, Smartphone
} from 'lucide-react';

export default function LandingPage() {
  const features = [
    {
      title: 'Interactive Chart Terminal',
      description: 'High-performance TradingView Lightweight Charts with candlestick data, volume histograms, and technical overlays.',
      icon: BarChart2,
    },
    {
      title: 'Visual Strategy Builder',
      description: 'Build sophisticated algorithmic strategies using validated JSON condition trees without writing boilerplate code.',
      icon: Cpu,
    },
    {
      title: 'Zero Look-Ahead Backtesting',
      description: 'Backtest strategies against actual historical Parquet datasets with realistic next-bar execution, slippage, and brokerage models.',
      icon: History,
    },
    {
      title: 'Simulated Paper Trading',
      description: 'Test ideas with virtual capital in a completely isolated environment with zero financial risk. Never connects to real brokers.',
      icon: Wallet,
    },
    {
      title: 'Market Replay System',
      description: 'Replay historical sessions tick-by-tick at configurable speeds (1x to 50x) with real-time WebSocket distribution.',
      icon: Zap,
    },
    {
      title: 'Web & Mobile Ready',
      description: 'Responsive trading interface optimized for desktop multi-pane terminals and smartphone native PWA & Capacitor apps.',
      icon: Smartphone,
    },
  ];

  return (
    <div className="min-h-screen bg-[#0B0E14] text-slate-100 flex flex-col justify-between">
      
      {/* Hero Section */}
      <section className="relative pt-16 pb-20 md:pt-24 md:pb-32 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto text-center">
        
        {/* Paper Trading Alert Badge */}
        <div className="inline-flex items-center space-x-2 px-3 py-1 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-400 text-xs font-semibold mb-6">
          <ShieldAlert className="w-4 h-4" />
          <span>Research & Paper Trading Platform — No Real Broker Orders</span>
        </div>

        <h1 className="text-4xl sm:text-6xl font-extrabold tracking-tight text-white mb-6">
          Institutional-Grade <br />
          <span className="bg-gradient-to-r from-blue-400 via-indigo-300 to-cyan-400 bg-clip-text text-transparent">
            Algorithmic Trading Research
          </span>
        </h1>

        <p className="max-w-2xl mx-auto text-base sm:text-lg text-gray-400 mb-8 leading-relaxed">
          AlgoSphere is a modular, cloud-ready quantitative research and paper-trading terminal.
          Analyze historical Parquet datasets, build visual multi-indicator strategies, execute rigorous backtests, and trade virtual capital seamlessly across Web & Mobile.
        </p>

        <div className="flex flex-col sm:flex-row items-center justify-center gap-4">
          <Link
            href="/dashboard"
            className="w-full sm:w-auto px-6 py-3 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-semibold text-sm shadow-lg shadow-blue-500/25 flex items-center justify-center space-x-2 transition"
          >
            <span>Launch Trading Terminal</span>
            <ArrowRight className="w-4 h-4" />
          </Link>
          <Link
            href="/login"
            className="w-full sm:w-auto px-6 py-3 rounded-lg bg-[#151922] hover:bg-[#1E2430] border border-[#2A3040] text-gray-200 font-semibold text-sm flex items-center justify-center space-x-2 transition"
          >
            <span>Sign In / Create Account</span>
          </Link>
        </div>

      </section>

      {/* Feature Grid */}
      <section className="py-16 bg-[#0E121A] border-y border-[#1E2430] px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto">
          <div className="text-center mb-12">
            <h2 className="text-2xl sm:text-3xl font-bold text-white mb-3">Core Platform Capabilities</h2>
            <p className="text-sm text-gray-400">Everything needed to model, backtest, and simulate strategies with professional rigor.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
            {features.map((f) => {
              const Icon = f.icon;
              return (
                <div key={f.title} className="p-6 rounded-xl bg-[#151922] border border-[#2A3040] hover:border-blue-500/40 transition">
                  <div className="w-10 h-10 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 mb-4">
                    <Icon className="w-5 h-5" />
                  </div>
                  <h3 className="text-base font-bold text-white mb-2">{f.title}</h3>
                  <p className="text-xs text-gray-400 leading-relaxed">{f.description}</p>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* Cloud & AWS Architecture Section */}
      <section className="py-16 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto">
        <div className="p-8 rounded-2xl bg-gradient-to-br from-[#151922] to-[#0E121A] border border-[#2A3040]">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 items-center">
            <div>
              <div className="inline-flex items-center space-x-2 text-xs font-semibold text-blue-400 uppercase tracking-wider mb-2">
                <Cloud className="w-4 h-4" />
                <span>AWS Cloud Native Architecture</span>
              </div>
              <h2 className="text-2xl sm:text-3xl font-bold text-white mb-4">
                Designed for Reliability, Data Isolation & Cloud Scale
              </h2>
              <p className="text-xs sm:text-sm text-gray-400 mb-6 leading-relaxed">
                AlgoSphere is engineered to operate on AWS Lab Maker infrastructure, integrating Amazon Aurora MySQL, DynamoDB, S3 Parquet datasets, SQS ingestion queues, and Cognito identity tokens with automated local resilience.
              </p>

              <div className="grid grid-cols-2 gap-3 text-xs text-gray-300">
                <div className="flex items-center space-x-2">
                  <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0" />
                  <span>PyArrow Parquet Processing</span>
                </div>
                <div className="flex items-center space-x-2">
                  <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0" />
                  <span>Aurora MySQL & DynamoDB</span>
                </div>
                <div className="flex items-center space-x-2">
                  <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0" />
                  <span>Zero Look-Ahead Engine</span>
                </div>
                <div className="flex items-center space-x-2">
                  <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0" />
                  <span>Capacitor Mobile Ready</span>
                </div>
              </div>
            </div>

            <div className="bg-[#0B0E14] p-5 rounded-xl border border-[#2A3040] font-mono text-xs text-gray-300 space-y-2">
              <div className="text-blue-400 font-bold border-b border-[#2A3040] pb-2">
                // System Architecture Blueprint
              </div>
              <p className="text-gray-400"><span className="text-emerald-400">Database:</span> Amazon Aurora MySQL + DynamoDB</p>
              <p className="text-gray-400"><span className="text-emerald-400">Historical Storage:</span> Amazon S3 (Snappy Parquet)</p>
              <p className="text-gray-400"><span className="text-emerald-400">Backend:</span> FastAPI 0.165 + PyArrow + WebSockets</p>
              <p className="text-gray-400"><span className="text-emerald-400">Frontend:</span> Next.js 14 + Lightweight Charts + Tailwind</p>
              <p className="text-gray-400"><span className="text-emerald-400">Mobile:</span> PWA Manifest + Capacitor iOS/Android</p>
              <p className="text-gray-400"><span className="text-amber-400">Execution Safety:</span> Strictly Simulated Paper Trading</p>
            </div>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer className="py-6 border-t border-[#1E2430] bg-[#0B0E14] text-center text-xs text-gray-500">
        <p>© 2026 AlgoSphere Platform. Built for quantitative trading research & simulation.</p>
      </footer>

    </div>
  );
}
