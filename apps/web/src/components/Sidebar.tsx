"use client";

import { useEffect, useState } from "react";
import { Plus, Search, Trash2 } from "lucide-react";
import { createSession, listSessions, type SessionSummary } from "@/lib/chatApi";
import Logo from "@/components/Logo";

interface SidebarProps {
  activeSessionId: string | null;
  onSelect: (id: string) => void;
  onDelete?: (id: string) => void;
  refreshKey?: number;
}

function getFormatTone(format: string): string {
  if (format === "xlsx") return "bg-emerald-50 text-emerald-700";
  if (format === "pptx") return "bg-orange-50 text-orange-700";
  if (format === "pdf") return "bg-fuchsia-50 text-fuchsia-700";
  return "bg-blue-50 text-blue-700";
}

function getSessionSubtitle(session: SessionSummary): string {
  const formats = session.output_formats || [];
  if (formats.length === 0) return "继续这个会话中的任务";
  return `已生成 ${formats.map((format) => format.toUpperCase()).join("、")} 文件`;
}

function getRelativeLabel(index: number, active: boolean): string {
  if (active) return "刚刚";
  if (index === 1) return "2小时前";
  if (index < 4) return "昨天";
  return "上周";
}

export default function Sidebar({
  activeSessionId,
  onSelect,
  onDelete,
  refreshKey = 0,
}: SidebarProps) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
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
      setSessions((prev) => [{ id: session.id, title: session.title, output_formats: [] }, ...prev]);
      onSelect(session.id);
    } catch (error: any) {
      alert(error.message || "创建会话失败");
    } finally {
      setLoading(false);
    }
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
    <aside className="flex w-[302px] flex-shrink-0 flex-col border-r border-[#ddd2bf] bg-[#efe7da] text-[#342c24]">
      <div className="flex items-center justify-between border-b border-[#ddd2bf] px-4 py-5">
        <div className="flex items-center gap-3">
          <Logo size={40} />
          <div>
            <p className="text-[15px] font-semibold tracking-tight">DocFlow</p>
          </div>
        </div>
        <span className="rounded-xl bg-[#e6dccd] px-3 py-1.5 text-[12px] font-medium text-[#7c6d5a]">
          Agent
        </span>
      </div>

      <div className="p-4 pb-2.5">
        <button
          onClick={handleNew}
          disabled={loading}
          className="flex w-full items-center gap-3 rounded-2xl border border-[#e5d9c7] bg-white px-4 py-3 text-left text-[14px] font-semibold text-[#2f2922] shadow-[0_1px_0_rgba(128,95,55,0.05)] transition hover:border-[#dcb795] disabled:opacity-50"
        >
          <Plus size={18} className="text-[#cf5b2c]" strokeWidth={2.2} />
          新建对话
        </button>
      </div>

      <div className="px-4 pb-4">
        <div className="flex items-center gap-3 rounded-2xl bg-[#ebe2d2] px-4 py-3 text-[#9b8d79]">
          <Search size={14} strokeWidth={2} />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索对话..."
            className="w-full bg-transparent text-[13px] outline-none placeholder:text-[#aa9d89]"
          />
        </div>
      </div>

      <div className="px-5 pb-2 text-[12px] font-medium text-[#a0917b]">最近</div>

      <div className="flex-1 overflow-y-auto px-3 pb-4">
        <div className="space-y-3">
          {filtered.map((session, index) => {
            const active = session.id === activeSessionId;
            const formats = session.output_formats || [];
            return (
              <div
                key={session.id}
                onClick={() => onSelect(session.id)}
                className={`group cursor-pointer rounded-2xl border px-4 py-3 transition ${
                  active
                    ? "border-[#e4cfb6] bg-white shadow-[0_6px_18px_rgba(121,84,42,0.08)]"
                    : "border-transparent bg-transparent hover:border-[#e2d6c4] hover:bg-[#f5efe4]"
                }`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-[14px] font-semibold leading-none text-[#2f2922]">
                        {session.title}
                      </p>
                      {formats.map((format) => (
                        <span
                          key={format}
                          className={`rounded-xl px-2 py-0.5 text-[10px] font-semibold ${getFormatTone(format)}`}
                        >
                          {format.toUpperCase()}
                        </span>
                      ))}
                    </div>
                    <p className="mt-2 line-clamp-2 text-[12px] leading-5 text-[#6d6050]">
                      {getSessionSubtitle(session)}
                    </p>
                  </div>
                  <button
                    onClick={(event) => {
                      event.stopPropagation();
                      onDelete?.(session.id);
                    }}
                    className="rounded-lg p-1.5 text-[#b0a08b] opacity-0 transition hover:bg-[#f8efe7] hover:text-[#cf5b2c] group-hover:opacity-100"
                    title="删除"
                  >
                    <Trash2 size={15} strokeWidth={2} />
                  </button>
                </div>
                <div className="mt-2 flex items-center justify-between text-[11px] text-[#9b8d79]">
                  <span>{active ? "正在处理" : "已保存会话"}</span>
                  <span>{getRelativeLabel(index, active)}</span>
                </div>
                {active ? <div className="mt-2.5 h-1 rounded-full bg-[#cf5b2c]" /> : null}
              </div>
            );
          })}
          {filtered.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-[#d8cbb9] px-4 py-8 text-center text-[13px] text-[#9f8f78]">
              {search ? "没有匹配的会话" : "还没有会话"}
            </div>
          ) : null}
        </div>
      </div>

      <div className="border-t border-[#ddd2bf] px-5 py-4 text-[11px] text-[#9f917d]">
        v0.1.1 · 办公文档工作台
      </div>
    </aside>
  );
}
