"use client";

import {
  ArrowUpRight,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  CircleDot,
  Clock3,
  FileText,
  FolderOpen,
  LayoutPanelTop,
  MoreHorizontal,
  Paperclip,
  Plus,
  Search,
  Send,
  Sparkles,
} from "lucide-react";
import { useState } from "react";

const conversations = [
  { title: "智能制造行业报告", meta: "刚刚", active: true },
  { title: "Q3 项目复盘", meta: "昨天" },
  { title: "客户访谈纪要", meta: "7 月 16 日" },
  { title: "产品发布会演示稿", meta: "7 月 14 日" },
];

const planItems = [
  "检索 5 个权威来源并去除重复信息",
  "生成 8 页叙事结构，突出趋势与决策建议",
  "按商业汇报模板生成 PowerPoint",
  "校验正文、引用与页面文本溢出",
];

export default function WorkspaceDemo() {
  const [confirmed, setConfirmed] = useState(false);
  const [message, setMessage] = useState("");

  return (
    <main className="min-h-[100dvh] bg-[#f5f6f7] p-3 font-sans text-[#16191d] md:p-5">
      <div className="mx-auto grid min-h-[calc(100dvh-24px)] max-w-[1560px] overflow-hidden rounded-[20px] border border-[#dfe3e7] bg-white shadow-[0_20px_60px_rgba(15,23,42,0.08)] md:grid-cols-[244px_minmax(0,1fr)]">
        <aside className="hidden border-r border-[#e7eaed] bg-[#fbfcfc] p-4 md:flex md:flex-col">
          <div className="flex items-center justify-between px-1">
            <div className="flex items-center gap-2 font-semibold tracking-tight">
              <span className="grid h-7 w-7 place-items-center rounded-lg bg-[#16191d] text-white">
                <LayoutPanelTop size={15} strokeWidth={2.2} />
              </span>
              DocFlow
            </div>
            <button className="grid h-7 w-7 place-items-center rounded-md text-[#67707a] transition hover:bg-[#edf0f2] hover:text-[#16191d]">
              <MoreHorizontal size={17} />
            </button>
          </div>

          <button className="mt-7 flex h-10 items-center justify-between rounded-lg bg-[#16191d] px-3 text-sm font-medium text-white transition hover:bg-[#30363c] active:translate-y-px">
            新建任务 <Plus size={16} />
          </button>

          <nav className="mt-6 space-y-1 text-sm">
            <a className="flex items-center gap-2 rounded-lg px-3 py-2 text-[#4e5863] hover:bg-[#f0f2f3]" href="#workspace">
              <Sparkles size={16} /> 工作台
            </a>
            <a className="flex items-center gap-2 rounded-lg px-3 py-2 text-[#4e5863] hover:bg-[#f0f2f3]" href="#files">
              <FolderOpen size={16} /> 文件库
            </a>
          </nav>

          <div className="mt-8">
            <div className="mb-3 flex items-center justify-between px-2 text-[11px] font-semibold uppercase tracking-[0.12em] text-[#89929b]">
              最近任务 <button aria-label="搜索任务"><Search size={14} /></button>
            </div>
            <div className="space-y-1">
              {conversations.map((conversation) => (
                <button
                  key={conversation.title}
                  className={`w-full rounded-lg px-3 py-2 text-left transition ${
                    conversation.active ? "bg-[#eaf0f5]" : "hover:bg-[#f0f2f3]"
                  }`}
                >
                  <p className="truncate text-[13px] font-medium text-[#29313a]">{conversation.title}</p>
                  <p className="mt-0.5 text-[11px] text-[#8a939c]">{conversation.meta}</p>
                </button>
              ))}
            </div>
          </div>

          <div className="mt-auto rounded-xl border border-[#e5e8eb] bg-white p-3">
            <p className="text-xs font-medium text-[#4e5863]">本地优先</p>
            <p className="mt-1 text-[11px] leading-4 text-[#89929b]">任务、文件与反馈都保存在本机。</p>
          </div>
        </aside>

        <section id="workspace" className="grid min-w-0 grid-rows-[auto_1fr_auto] bg-white">
          <header className="flex h-[68px] items-center justify-between border-b border-[#e7eaed] px-5 md:px-8">
            <div>
              <div className="flex items-center gap-2 text-[11px] font-medium text-[#7a858f]">
                工作台 <span className="text-[#b1b7bc]">/</span> 研究型演示文稿
              </div>
              <h1 className="mt-1 text-[15px] font-semibold tracking-tight">智能制造行业报告</h1>
            </div>
            <div className="flex items-center gap-2">
              <button className="hidden items-center gap-1.5 rounded-lg border border-[#dfe3e7] px-3 py-2 text-xs font-medium text-[#4e5863] hover:bg-[#f6f7f8] sm:flex">
                <Clock3 size={14} /> 任务记录
              </button>
              <button className="grid h-9 w-9 place-items-center rounded-lg border border-[#dfe3e7] text-[#59636d] hover:bg-[#f6f7f8]" aria-label="更多操作">
                <MoreHorizontal size={17} />
              </button>
            </div>
          </header>

          <div className="grid min-h-0 lg:grid-cols-[minmax(0,1fr)_320px]">
            <div className="min-w-0 overflow-y-auto px-5 py-8 md:px-10 lg:px-12">
              <div className="mx-auto max-w-[720px]">
                <div className="flex items-center gap-3">
                  <span className="grid h-8 w-8 place-items-center rounded-full bg-[#e8f2ec] text-[#28734a]"><Bot size={17} /></span>
                  <p className="text-sm font-medium">DocFlow</p>
                  <span className="text-xs text-[#9098a1]">10:42</span>
                </div>
                <div className="ml-11 mt-2 max-w-[580px] text-[15px] leading-7 text-[#424b54]">
                  我已完成资料筛选，并整理了一份面向管理层的 8 页 PowerPoint 计划。确认后将创建文件、写入内容并做版式校验。
                </div>

                <div className="mt-7 overflow-hidden rounded-xl border border-[#dce2e6] bg-white">
                  <div className="flex items-start justify-between border-b border-[#e8ebee] bg-[#fafbfc] px-5 py-4">
                    <div>
                      <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#6f7b85]">待审阅计划</p>
                      <h2 className="mt-1 text-lg font-semibold tracking-tight">智能制造：行业趋势与行动建议</h2>
                    </div>
                    <span className="inline-flex items-center gap-1 rounded-md bg-[#fff4d9] px-2 py-1 text-[11px] font-medium text-[#8b5d06]"><CircleDot size={12} /> 等待确认</span>
                  </div>

                  <div className="grid gap-6 px-5 py-5 md:grid-cols-[1.15fr_.85fr]">
                    <div>
                      <p className="text-xs font-semibold text-[#65717b]">本次会完成</p>
                      <ol className="mt-3 space-y-3">
                        {planItems.map((item, index) => (
                          <li key={item} className="flex gap-3 text-sm leading-5 text-[#424b54]">
                            <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full border border-[#d6dce0] text-[10px] font-semibold text-[#6a747d]">{index + 1}</span>
                            {item}
                          </li>
                        ))}
                      </ol>
                    </div>
                    <div className="rounded-lg bg-[#f5f7f8] p-4">
                      <p className="text-xs font-semibold text-[#65717b]">交付标准</p>
                      <div className="mt-3 space-y-3 text-[13px] text-[#4e5863]">
                        <p className="flex gap-2"><Check size={15} className="mt-0.5 text-[#28734a]" />8 页演示文稿</p>
                        <p className="flex gap-2"><Check size={15} className="mt-0.5 text-[#28734a]" />每页保留可追溯来源</p>
                        <p className="flex gap-2"><Check size={15} className="mt-0.5 text-[#28734a]" />完成后执行文本与版式校验</p>
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-col gap-3 border-t border-[#e8ebee] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
                    <button className="text-sm font-medium text-[#61707b] hover:text-[#16191d]">调整计划</button>
                    <button
                      onClick={() => setConfirmed(true)}
                      className={`inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium text-white transition active:translate-y-px ${
                        confirmed ? "bg-[#28734a]" : "bg-[#16191d] hover:bg-[#30363c]"
                      }`}
                    >
                      {confirmed ? <><Check size={16} /> 已确认执行</> : <>确认并生成 <ArrowUpRight size={16} /></>}
                    </button>
                  </div>
                </div>

                <div className="mt-10 flex justify-end gap-3">
                  <div className="max-w-[520px] rounded-xl bg-[#16191d] px-4 py-3 text-sm leading-6 text-white">
                    重点放在产业趋势、关键技术、市场格局和未来 12 个月的行动建议。
                  </div>
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-[#eaf0f5] text-xs font-semibold text-[#4e5863]">XW</span>
                </div>
              </div>
            </div>

            <aside className="hidden border-l border-[#e7eaed] bg-[#fcfcfd] p-5 lg:block">
              <div className="flex items-center justify-between">
                <p className="text-sm font-semibold">任务状态</p>
                <ChevronDown size={16} className="text-[#85909a]" />
              </div>
              <div className="mt-6 border-l border-[#dce2e6] pl-4">
                {[
                  ["资料准备", "完成", true],
                  ["结构化计划", "完成", true],
                  ["确认执行", confirmed ? "已确认" : "等待你确认", confirmed],
                  ["生成与校验", "尚未开始", false],
                ].map(([name, status, done], index) => (
                  <div key={String(name)} className="relative pb-6 last:pb-0">
                    <span className={`absolute -left-[21px] top-0 grid h-3.5 w-3.5 place-items-center rounded-full border-2 border-[#fcfcfd] ${done ? "bg-[#28734a]" : index === 2 ? "bg-[#df9d26]" : "bg-[#c8d0d5]"}`} />
                    <p className="text-[13px] font-medium text-[#3f4952]">{name}</p>
                    <p className="mt-1 text-[11px] text-[#8a949d]">{status}</p>
                  </div>
                ))}
              </div>

              <div className="mt-8 border-t border-[#e7eaed] pt-6">
                <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#88929b]">预计交付</p>
                <div className="mt-3 flex items-center gap-3 rounded-lg border border-[#e3e7ea] bg-white p-3">
                  <span className="grid h-9 w-9 place-items-center rounded-md bg-[#fff0e8] text-[#c75d24]"><FileText size={18} /></span>
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-medium">智能制造行业报告.pptx</p>
                    <p className="mt-0.5 text-[11px] text-[#8a949d]">8 页 · 生成后自动校验</p>
                  </div>
                </div>
              </div>
            </aside>
          </div>

          <form
            onSubmit={(event) => {
              event.preventDefault();
              setMessage("");
            }}
            className="border-t border-[#e7eaed] bg-white px-5 py-4 md:px-8"
          >
            <div className="mx-auto flex max-w-[920px] items-center gap-3 rounded-xl border border-[#dce2e6] bg-[#fbfcfc] px-3 py-2 shadow-[0_1px_2px_rgba(15,23,42,0.04)] focus-within:border-[#aeb8c0]">
              <button type="button" className="grid h-8 w-8 place-items-center rounded-md text-[#6c7781] hover:bg-[#edf0f2]" aria-label="添加附件"><Paperclip size={17} /></button>
              <input
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-[#929ba3]"
                placeholder="补充要求，或直接确认当前计划…"
              />
              <button type="submit" className="grid h-8 w-8 place-items-center rounded-md bg-[#16191d] text-white hover:bg-[#30363c]" aria-label="发送"><Send size={15} /></button>
            </div>
          </form>
        </section>
      </div>
    </main>
  );
}
