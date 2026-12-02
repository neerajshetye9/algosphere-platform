'use client';

import React, { useEffect, useRef, useState } from 'react';
import { Play, Pause, Square, Zap, Clock } from 'lucide-react';
import { api } from '@/lib/api';
import { marketWS } from '@/lib/websocket';

interface ReplayControlsProps {
  currentSymbol: string;
  timeframe: string;
  onReplayTimestamp?: (timestamp: string | null) => void;
  onReplayStart?: (sessionId: string, firstTimestamp?: string | null) => void;
  onReplayStop?: () => void;
  selectedStartAt?: string | null;
  onPickStart?: (enabled: boolean) => void;
  onClearStart?: () => void;
}

export default function ReplayControls({ currentSymbol, timeframe, onReplayTimestamp, onReplayStart, onReplayStop, selectedStartAt, onPickStart, onClearStart }: ReplayControlsProps) {
  const [status, setStatus] = useState<'IDLE' | 'RUNNING' | 'PAUSED'>('IDLE');
  const [speed, setSpeed] = useState<number>(10);
  const [loading, setLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ current: number; total: number } | null>(null);
  const [pickMode, setPickMode] = useState(false);
  const onReplayStopRef = useRef(onReplayStop);
  onReplayStopRef.current = onReplayStop;

  useEffect(() => {
    if (selectedStartAt) {
      setPickMode(false);
    }
  }, [selectedStartAt]);

  useEffect(() => {
    if (status !== 'RUNNING') return;
    const timer = window.setInterval(async () => {
      try {
        const result = await api.controlReplay('status');
        setProgress({ current: result.current_index || 0, total: result.total_candles || 0 });
        if (!result.is_running) {
          if (sessionId) marketWS.unsubscribeReplay(sessionId);
          setSessionId(null);
          setStatus('IDLE');
          onReplayStopRef.current?.();
        }
      } catch (e) {
        console.error(e);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [status, sessionId]);

  const handleStart = async () => {
    setLoading(true);
    try {
      const result = await api.controlReplay('start', currentSymbol, speed, timeframe, selectedStartAt || undefined);
      if (result.session_id) {
        setSessionId(result.session_id);
        marketWS.subscribeReplay(result.session_id);
        onReplayStart?.(result.session_id, result.first_replay_timestamp || selectedStartAt || null);
      }
      onReplayTimestamp?.(result.first_replay_timestamp || null);
      setProgress({ current: 0, total: result.candles_loaded || 0 });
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
      if (sessionId) marketWS.unsubscribeReplay(sessionId);
      setSessionId(null);
      setProgress(null);
      setStatus('IDLE');
      onReplayTimestamp?.(null);
      onReplayStop?.();
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleSpeedChange = async (newSpeed: number) => {
    setSpeed(newSpeed);
    if (status !== 'IDLE') {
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
        {progress && progress.total > 0 && <span className="text-gray-500 font-mono">{progress.current.toLocaleString()} / {progress.total.toLocaleString()}</span>}
      </div>

      {/* Control Buttons */}
      <div className="flex items-center space-x-1.5">
        {status === 'IDLE' ? (
          <>
          <button
            onClick={() => {
              const next = !pickMode;
              setPickMode(next);
              onPickStart?.(next);
            }}
            className={`rounded px-2.5 py-1 font-medium transition ${pickMode ? 'bg-amber-500/20 text-amber-200 border border-amber-400/40' : 'bg-[#1e2430] text-gray-300 hover:text-white'}`}
            title="Choose a candle on the chart as the replay start"
          >
            {pickMode ? 'Click a candle…' : selectedStartAt ? 'Change start candle' : 'Select start candle'}
          </button>
          <button
            onClick={handleStart}
            disabled={loading}
            className="flex items-center space-x-1 px-3 py-1 rounded bg-blue-600 hover:bg-blue-700 text-white font-medium transition"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            <span>Replay from {selectedStartAt ? 'selected candle' : 'start'}</span>
          </button>
          </>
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
          {[1, 2, 5, 10, 25, 50].map((s) => (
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

      {selectedStartAt && status === 'IDLE' && (
        <div className="w-full border-t border-[#2A3040] pt-2 text-[11px] text-amber-200">
          Selected start · {selectedStartAt} IST
          <button className="ml-2 text-gray-400 underline hover:text-white" onClick={onClearStart}>clear</button>
        </div>
      )}

    </div>
  );
}
