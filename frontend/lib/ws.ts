"use client";

let socket: WebSocket | null = null;
const listeners: Set<(data: Record<string, unknown>) => void> = new Set();

export function connectWS() {
  if (socket && socket.readyState < 2) return;
  socket = new WebSocket("ws://localhost:8000/ws");
  socket.onmessage = (e) => {
    try {
      const data = JSON.parse(e.data);
      listeners.forEach((fn) => fn(data));
    } catch {}
  };
  socket.onclose = () => {
    setTimeout(connectWS, 3000);
  };
}

export function onWsEvent(fn: (data: Record<string, unknown>) => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
