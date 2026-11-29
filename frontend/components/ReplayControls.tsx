'use client';

import React, { useState } from 'react';
import { Play, Pause, Square, Zap, Clock } from 'lucide-react';
import { api } from '@/lib/api';

interface ReplayControlsProps {
  currentSymbol: string;
  timeframe: string;
}

export default function ReplayControls({ currentSymbol, timeframe }: ReplayControlsProps) {
  const [status, setStatus] = useState<'IDLE' | 'RUNNING' | 'PAUSED'>('IDLE');
  const [speed, setSpeed] = useState<number>(2.0);
  const [loading, setLoading] = useState(false);

  const handleStart = async () => {
    setLoading(true);
    try {
      await api.controlReplay('start', currentSymbol, speed, timeframe);
      setStatus('RUNNING');
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handlePause = async () => {
    setLoading(true);
    try {
      await api.controlReplay('pause');
      setStatus('PAUSED');
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleResume = async () => {
    setLoading(true);
    try {
      await api.controlReplay('resume');
      setStatus('RUNNING');
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleStop = async () => {
    setLoading(true);
    try {
      await api.controlReplay('stop');
      setStatus('IDLE');
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleSpeedChange = async (newSpeed: number) => {
    setSpeed(newSpeed);
    if (status === 'RUNNING') {
      try {
        await api.controlReplay('set_speed', undefined, newSpeed);
      } catch (e) {
        console.error(e);
      }
    }
  };

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 p-2 bg-[#151922] border border-[#2A3040] rounded-lg text-xs">
      
      {/* Status indicator */}
      <div className="flex items-center space-x-2">
        <span className="flex h-2 w-2 relative">
          {status === 'RUNNING' && (
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
          )}
          <span
            className={`relative inline-flex rounded-full h-2 w-2 ${
              status === 'RUNNING'
                ? 'bg-emerald-500'
                : status === 'PAUSED'
                ? 'bg-amber-500'
                : 'bg-gray-500'
            }`}
          ></span>
        </span>
        <span className="font-semibold text-gray-200 uppercase tracking-wide">
          {status === 'RUNNING' ? 'REPLAY STREAMING' : status === 'PAUSED' ? 'REPLAY PAUSED' : 'HISTORICAL MODE'}
        </span>
        <span className="text-gray-500 font-mono">({currentSymbol})</span>
      </div>

      {/* Control Buttons */}
      <div className="flex items-center space-x-1.5">
        {status === 'IDLE' ? (
          <button
            onClick={handleStart}
            disabled={loading}
            className="flex items-center space-x-1 px-3 py-1 rounded bg-blue-600 hover:bg-blue-700 text-white font-medium transition"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            <span>Start Replay</span>
          </button>
        ) : (
          <>
            {status === 'RUNNING' ? (
              <button
                onClick={handlePause}
                disabled={loading}
                className="flex items-center space-x-1 px-2.5 py-1 rounded bg-amber-600/20 text-amber-400 border border-amber-500/30 hover:bg-amber-600/30 transition"
              >
                <Pause className="w-3.5 h-3.5" />
                <span>Pause</span>
              </button>
            ) : (
              <button
                onClick={handleResume}
                disabled={loading}
                className="flex items-center space-x-1 px-2.5 py-1 rounded bg-emerald-600/20 text-emerald-400 border border-emerald-500/30 hover:bg-emerald-600/30 transition"
              >
                <Play className="w-3.5 h-3.5" />
                <span>Resume</span>
              </button>
            )}

            <button
              onClick={handleStop}
              disabled={loading}
              className="p-1 rounded bg-rose-600/20 text-rose-400 border border-rose-500/30 hover:bg-rose-600/30 transition"
              title="Stop Replay"
            >
              <Square className="w-3.5 h-3.5" />
            </button>
          </>
        )}

        {/* Speed Selector */}
        <div className="flex items-center space-x-1 pl-2 border-l border-[#2A3040]">
          <Zap className="w-3.5 h-3.5 text-gray-400" />
          {[1, 2, 5, 10].map((s) => (
            <button
              key={s}
              onClick={() => handleSpeedChange(s)}
              className={`px-1.5 py-0.5 rounded font-mono text-[10px] transition ${
                speed === s
                  ? 'bg-blue-600 text-white font-bold'
                  : 'bg-[#1E2430] text-gray-400 hover:text-white'
              }`}
            >
              {s}x
            </button>
          ))}
        </div>
      </div>

    </div>
  );
}
