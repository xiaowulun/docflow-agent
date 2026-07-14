"use client";

import { useState, useCallback } from "react";
import Sidebar from "@/components/Sidebar";
import ChatWindow from "@/components/ChatWindow";
import StatePanel from "@/components/StatePanel";
import { deleteSession, type TaskEvent } from "@/lib/chatApi";

export interface SessionInfo {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
}

export default function Home() {
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [stateRefreshKey, setStateRefreshKey] = useState(0);
  const [sidebarRefreshKey, setSidebarRefreshKey] = useState(0);
  const [liveTaskState, setLiveTaskState] = useState<{
    sessionId: string;
    task: TaskEvent | null;
  } | null>(null);

  const handleMessageSent = useCallback(() => {
    setStateRefreshKey((k) => k + 1);
    setSidebarRefreshKey((k) => k + 1);
  }, []);

  const handleTaskEventChange = useCallback(
    (sessionId: string, task: TaskEvent | null) => {
      if (!task) {
        setLiveTaskState((current) =>
          current?.sessionId === sessionId ? null : current
        );
        return;
      }
      setLiveTaskState({ sessionId, task });
    },
    []
  );

  const handleDeleteSession = useCallback(
    async (deletedId: string) => {
      // 1. 先清除活跃会话 ID，让 ChatWindow 停止请求
      setActiveSessionId(null);
      setLiveTaskState((current) =>
        current?.sessionId === deletedId ? null : current
      );
      // 2. 再执行删除
      try {
        await deleteSession(deletedId);
      } catch {
        // 忽略
      }
      // 3. 刷新侧边栏
      setSidebarRefreshKey((k) => k + 1);
    },
    []
  );

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#f7f1e8] text-[#342c24]">
      <Sidebar
        activeSessionId={activeSessionId}
        onSelect={setActiveSessionId}
        onDelete={handleDeleteSession}
        refreshKey={sidebarRefreshKey}
      />
      <ChatWindow
        sessionId={activeSessionId}
        onMessageSent={handleMessageSent}
        onTaskEventChange={handleTaskEventChange}
      />
      <StatePanel
        sessionId={activeSessionId}
        refreshKey={stateRefreshKey}
        liveTaskEvent={
          liveTaskState?.sessionId === activeSessionId
            ? liveTaskState.task
            : null
        }
      />
    </div>
  );
}
