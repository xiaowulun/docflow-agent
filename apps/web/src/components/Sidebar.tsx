"use client";

import { useEffect, useState } from "react";
import { Plus, MessageSquare, Trash2, Search } from "lucide-react";
import { listSessions, createSession, deleteSession } from "@/lib/chatApi";
import Logo from "@/components/Logo";

interface SidebarProps {
  activeSessionId: string | null;
  onSelect: (id: string) => void;
  onDelete?: (id: string) => void;
  refreshKey?: number;
}

export default function Sidebar({ activeSessionId, onSelect, onDelete, refreshKey = 0 }: SidebarProps) {
  const [sessions, setSessions] = useState<{ id: string; title: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState("");

  const refresh = async () => {
    try {
      const data = await listSessions();
      setSessions(data);
      return data;
    } catch {
      return [];
    }
  };

  const handleNew = async () => {
    setLoading(true);
    try {
      const session = await createSession();
      setSessions((prev) => [{ id: session.id, title: session.title }, ...prev]);
      onSelect(session.id);
      return session;
    } catch (e: any) {
      alert(e.message || "创建会话失败");
      return null;
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = (id: string) => {
    onDelete?.(id);
  };

  useEffect(() => {
    const init = async () => {
      const data = await refresh();
      if (data.length > 0) {
        if (!activeSessionId) onSelect(data[0].id);
      } else {
        await handleNew();
      }
    };
    init();
  }, []);

  useEffect(() => {
    if (refreshKey > 0) refresh();
  }, [refreshKey]);

  const filtered = search
    ? sessions.filter((s) => s.title.toLowerCase().includes(search.toLowerCase()))
    : sessions;

  return (
    <aside className="flex w-64 flex-shrink-0 flex-col border-r border-gray-100 bg-[#fafafa]">
      {/* New Chat */}
      <div className="p-3 pb-2">
        <button
          onClick={handleNew}
          disabled={loading}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-gray-900 px-3 py-2.5 text-[13px] font-medium text-white transition-all hover:bg-gray-800 disabled:opacity-40 shadow-sm"
        >
          <Plus size={15} strokeWidth={2} />
          新建聊天
        </button>
      </div>

      {/* Search */}
      <div className="px-3 pb-2">
        <div className="flex items-center gap-2 rounded-lg bg-white border border-gray-200/80 px-2.5 py-1.5 transition focus-within:border-indigo-300 focus-within:ring-2 focus-within:ring-indigo-100">
          <Search size={13} className="text-gray-400 flex-shrink-0" strokeWidth={2} />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索会话"
            className="w-full bg-transparent text-[12px] text-gray-800 outline-none placeholder:text-gray-400"
          />
        </div>
      </div>

      {/* Sessions */}
      <div className="flex-1 overflow-y-auto px-2 pb-2">
        <p className="px-2.5 pb-1.5 pt-1 text-[10px] font-medium uppercase tracking-widest text-gray-400">
          聊天记录
        </p>
        {filtered.length === 0 ? (
          <p className="px-2 py-4 text-center text-[11px] text-gray-400">
            {search ? "无匹配结果" : "暂无聊天"}
          </p>
        ) : (
          filtered.map((s) => {
            const active = activeSessionId === s.id;
            return (
              <div
                key={s.id}
                onClick={() => onSelect(s.id)}
                className={`group relative mb-0.5 flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[12px] transition-all ${
                  active
                    ? "bg-white text-gray-900 shadow-sm border border-gray-200/80"
                    : "text-gray-500 hover:bg-white/60 hover:text-gray-800 border border-transparent"
                }`}
              >
                <MessageSquare size={13} className="flex-shrink-0 text-gray-400" strokeWidth={2} />
                <span className="flex-1 truncate">{s.title}</span>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDelete(s.id);
                  }}
                  className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded text-gray-400 opacity-0 transition hover:bg-red-50 hover:text-red-500 group-hover:opacity-100"
                >
                  <Trash2 size={12} strokeWidth={2} />
                </button>
              </div>
            );
          })
        )}
      </div>

      {/* Bottom: Profile */}
      <div className="border-t border-gray-100 p-3">
        <div className="flex items-center gap-3 rounded-lg px-2.5 py-2.5 transition hover:bg-white/60 cursor-pointer">
          <Logo size={36} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-[13px] font-semibold text-gray-800">DocFlow</p>
            <p className="text-[11px] text-gray-400">办公文档助手</p>
          </div>
        </div>
      </div>
    </aside>
  );
}
