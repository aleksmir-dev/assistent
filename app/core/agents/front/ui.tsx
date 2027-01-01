// app/core/agents/front/ui.tsx
//
// Экран «Агенты» (порт src/components/admin/pages/Agents.tsx assistent-ai.ru):
// директор/конструктор/планировщик — прогресс к цели, агенты, план на день,
// задачи, вопросы владельцу, лента, чат с агентами, инструменты (pptx/картинка).
// API: /api/agents/* (overview, think, stop, resume, tasks/…, requests/…),
// /api/agent-chat/* (thread, send), /api/agents/pptx, /api/agents/draw.

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge, Button, Card, CardBody, CardHeader, Empty, Loading, call, errorText } from "@neurocad/module-entry";

type AgentInfo = {
  name: string;
  status: string;
  last_action: string;
  last_action_ts?: string;
  last_thought_at?: string | null;
  spent_today_rub: number;
  spent_total_rub: number;
  idle_ticks: number;
};

type TaskInfo = {
  id: number;
  title: string;
  status: string;
  category: string;
  source: string;
  created_at?: string;
  finished_at?: string | null;
  summary?: string;
};

type Overview = {
  goal_rub: number;
  progress?: { goal_rub?: number; revenue_rub?: number; progress_pct?: number };
  stopped: boolean;
  sealed?: boolean;
  seal_reason?: string;
  daily_limit_rub: number;
  agents: AgentInfo[];
  plan: { day: string; diagnosis: string; status: string; tasks_total: number; tasks_done: number; result: string } | null;
  task_counts?: { total: number; open: number; done: number; review: number; failed: number };
  tasks: TaskInfo[];
  requests: { id: number; kind: string; title: string; body: string; from: string; ts: string }[];
  feed: { id: number; agent: string; kind: string; text: string; ts: string }[];
};

type ThreadMsg = { id: number; agent: string; kind: string; text: string; ts: string; date: string };

const AGENT_LABEL: Record<string, string> = {
  director: "Директор",
  builder: "Конструктор",
  chat: "Агент-чат",
  owner: "Вы",
  system: "Система",
};

const STATUS_LABEL: Record<string, string> = {
  idle: "свободен",
  thinking: "думает",
  working: "работает",
  blocked: "нужна помощь",
  stopped: "остановлен",
};

const TASK_STATUS: Record<string, string> = {
  backlog: "в очереди",
  queued: "готовится",
  running: "делается",
  review: "проверено",
  done: "готово",
  failed: "ошибка",
  rejected: "отклонено",
  cancelled_by_owner: "отменено",
  archived: "архив",
};

const num = (v: unknown, digits = 2) => (typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "0");
const muted = { color: "var(--text-muted, #6b7789)" } as const;

export function AgentsScreen() {
  const [data, setData] = useState<Overview | null>(null);
  const [thread, setThread] = useState<ThreadMsg[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [chatText, setChatText] = useState("");
  const [chatReply, setChatReply] = useState("");
  const [pptxPrompt, setPptxPrompt] = useState("");
  const [pptxUrl, setPptxUrl] = useState("");
  const [drawPrompt, setDrawPrompt] = useState("");
  const [drawUrl, setDrawUrl] = useState("");
  const [toolBusy, setToolBusy] = useState("");
  const [toolErr, setToolErr] = useState("");
  const timer = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      const [ov, th] = await Promise.all([
        call<Overview>("GET", "/api/agents/overview"),
        call<{ messages: ThreadMsg[] }>("GET", "/api/agent-chat/thread").catch(() => ({ messages: [] })),
      ]);
      setData(ov);
      setThread(th.messages ?? []);
      setErr("");
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    timer.current = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 15000);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [load]);

  async function act(path: string, label: string, body: Record<string, unknown> = {}) {
    setBusy(path);
    setMsg("");
    try {
      const r = await call<Record<string, unknown>>("POST", path, { body });
      if (path.includes("think")) {
        const n = Number(r.tasks_created ?? 0);
        setMsg(r.status === "ok" ? `Директор подумал: поставил задач ${n}` : `Статус: ${String(r.status)}`);
      } else {
        setMsg(label);
      }
      await load();
    } catch (e) {
      setMsg(errorText(e));
    } finally {
      setBusy("");
    }
  }

  async function answerRequest(id: number) {
    const text = (answers[id] || "").trim();
    if (!text) return;
    try {
      await call("POST", `/api/agents/requests/${id}/answer`, { body: { answer: text } });
      setAnswers((prev) => ({ ...prev, [id]: "" }));
      setMsg("Ответ передан агенту");
      await load();
    } catch (e) {
      setMsg(errorText(e));
    }
  }

  async function sendChat() {
    const text = chatText.trim();
    if (!text) return;
    setBusy("chat");
    setChatReply("");
    try {
      const r = await call<{ reply?: string; action?: string }>("POST", "/api/agent-chat/send", { body: { text } });
      setChatText("");
      setChatReply(r.reply || (r.action ? `Действие: ${r.action}` : "Отправлено"));
      await load();
    } catch (e) {
      setChatReply(errorText(e));
    } finally {
      setBusy("");
    }
  }

  async function makePptx() {
    const prompt = pptxPrompt.trim();
    if (!prompt) return;
    setToolBusy("pptx");
    setToolErr("");
    setPptxUrl("");
    try {
      const r = await call<{ url: string }>("POST", "/api/agents/pptx", { body: { prompt } });
      setPptxUrl(r.url);
    } catch (e) {
      setToolErr(errorText(e));
    } finally {
      setToolBusy("");
    }
  }

  async function makeDraw() {
    const prompt = drawPrompt.trim();
    if (!prompt) return;
    setToolBusy("draw");
    setToolErr("");
    setDrawUrl("");
    try {
      const r = await call<{ url: string }>("POST", "/api/agents/draw", { body: { prompt } });
      setDrawUrl(r.url);
    } catch (e) {
      setToolErr(errorText(e));
    } finally {
      setToolBusy("");
    }
  }

  if (loading && !data) return <Loading label="Загрузка агентов…" />;
  if (!data) {
    return (
      <div className="page" style={{ padding: 16 }}>
        <Card>
          <CardBody>
            <Empty title="Не удалось загрузить агентов" description={err} />
            <div style={{ marginTop: 10 }}>
              <Button onClick={() => void load()}>Повторить</Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  const p = data.progress;
  const progressPct = Math.min(100, Number(p?.progress_pct ?? 0));
  const runningTask = (data.tasks || []).find((t) => t.status === "running" || t.status === "queued");

  return (
    <div className="page" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Агенты</h1>
        <span style={muted}>
          Цель: {Number(data.goal_rub || 100000).toLocaleString("ru-RU")} ₽/мес · выручка {num(p?.revenue_rub)} ₽ ·
          прогресс {progressPct}%
        </span>
        <span style={{ flex: 1 }} />
        <Button size="sm" onClick={() => void load()}>Обновить</Button>
        <Button size="sm" disabled={!!busy} onClick={() => void act("/api/agents/think", "Директор подумал")}>
          {busy.includes("think") ? "Думает…" : "Дать план сейчас"}
        </Button>
        {data.stopped ? (
          <Button size="sm" variant="primary" disabled={!!busy} onClick={() => void act("/api/agents/resume", "Запущено")}>
            Запустить
          </Button>
        ) : (
          <Button size="sm" disabled={!!busy} onClick={() => void act("/api/agents/stop", "Остановлено")}>
            Стоп
          </Button>
        )}
        {runningTask ? (
          <Button
            size="sm"
            disabled={busy === "cancel"}
            onClick={() => void act("/api/agents/cancel-task", "Выполнение задачи отменено")}
          >
            Отменить выполнение
          </Button>
        ) : null}
      </div>

      {msg ? <Badge kind="accent">{msg}</Badge> : null}
      {err ? <Badge kind="danger">{err}</Badge> : null}
      {data.stopped ? (
        <Badge kind="warn">
          Агенты на паузе{data.sealed ? " (запечатаны)" : ""} — задачи не выполняются. Причина:{" "}
          {data.seal_reason || "остановлено владельцем"}
        </Badge>
      ) : null}

      <Card>
        <CardBody>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, marginBottom: 6 }}>
            <span>Выручка: {num(p?.revenue_rub)} ₽</span>
            <span style={muted}>
              лимит трат: {num(data.daily_limit_rub, 0)} ₽/сутки · задач: {data.task_counts?.open ?? 0} в работе,{" "}
              {data.task_counts?.review ?? 0} на проверке, {data.task_counts?.done ?? 0} готово,{" "}
              {data.task_counts?.failed ?? 0} ошибок
            </span>
          </div>
          <div style={{ height: 10, borderRadius: 6, background: "var(--bg-subtle, #eef2f7)", overflow: "hidden" }}>
            <div style={{ width: `${progressPct}%`, height: "100%", background: "var(--accent, #3b6fd4)" }} />
          </div>
        </CardBody>
      </Card>

      <div style={{ display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))" }}>
        {(data.agents || []).length === 0 ? (
          <Card>
            <CardBody>
              <span style={muted}>Агенты ещё не запускались — нажмите «Дать план сейчас», чтобы директор составил план.</span>
            </CardBody>
          </Card>
        ) : (
          (data.agents || []).map((a) => (
            <Card key={a.name}>
              <CardBody>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <b>{AGENT_LABEL[a.name] || a.name}</b>
                  <Badge kind={a.status === "blocked" ? "danger" : a.status === "idle" ? "ok" : "accent"}>
                    {STATUS_LABEL[a.status] || a.status}
                  </Badge>
                  <span style={{ flex: 1 }} />
                  <span style={muted}>сегодня {num(a.spent_today_rub, 3)} ₽</span>
                </div>
                <div style={{ marginTop: 6, fontSize: 13, ...muted }}>{a.last_action || "—"}</div>
                <div style={{ marginTop: 4, fontSize: 12, ...muted }}>
                  всего {num(a.spent_total_rub)} ₽{a.last_thought_at ? ` · думал ${a.last_thought_at}` : ""}
                </div>
              </CardBody>
            </Card>
          ))
        )}
      </div>

      {data.plan ? (
        <Card>
          <CardHeader title={`План на ${data.plan.day}`} />
          <CardBody>
            <div style={{ whiteSpace: "pre-wrap", fontSize: 14 }}>{data.plan.diagnosis || "—"}</div>
            <div style={{ marginTop: 8, ...muted, fontSize: 13 }}>
              Задач: {data.plan.tasks_total}, выполнено: {data.plan.tasks_done}
              {data.plan.result ? ` · ${data.plan.result}` : ""}
            </div>
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardHeader title={`Задачи (${data.tasks?.length ?? 0})`} />
        <CardBody>
          {(data.tasks || []).length === 0 ? (
            <span style={muted}>Задач пока нет.</span>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {(data.tasks || []).map((t) => (
                <div key={t.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5 }}>
                  <span style={muted}>#{t.id}</span>
                  <Badge kind={t.status === "failed" ? "danger" : t.status === "done" ? "ok" : t.status === "review" ? "accent" : "warn"}>
                    {TASK_STATUS[t.status] || t.status}
                  </Badge>
                  <span style={{ flex: 1 }}>{t.title}</span>
                  <span style={muted}>
                    {t.source} · {t.category}
                  </span>
                  {t.status === "review" ? (
                    <>
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => void act(`/api/agents/tasks/${t.id}/approve`, `Задача #${t.id} принята`)}
                      >
                        Принять
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => void act(`/api/agents/tasks/${t.id}/reject`, `Задача #${t.id} отклонена`)}
                      >
                        Отклонить
                      </Button>
                    </>
                  ) : null}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void act(`/api/agents/tasks/${t.id}/delete`, `Задача #${t.id} удалена`)}
                  >
                    ✕
                  </Button>
                </div>
              ))}
            </div>
          )}
        </CardBody>
      </Card>

      {(data.requests || []).length > 0 ? (
        <Card>
          <CardHeader title="Вопросы владельцу" />
          <CardBody>
            {data.requests.map((r) => (
              <div key={r.id} style={{ marginBottom: 12 }}>
                <div style={{ fontWeight: 600 }}>{r.title}</div>
                <div style={{ fontSize: 13, whiteSpace: "pre-wrap", ...muted }}>{r.body}</div>
                <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
                  <input
                    className="input"
                    style={{ maxWidth: 420 }}
                    value={answers[r.id] || ""}
                    onChange={(e) => setAnswers((prev) => ({ ...prev, [r.id]: e.target.value }))}
                    placeholder="Ответ агенту…"
                  />
                  <Button size="sm" variant="primary" onClick={() => void answerRequest(r.id)}>Ответить</Button>
                  <Button size="sm" onClick={() => void act(`/api/agents/requests/${r.id}/close`, "Вопрос закрыт")}>
                    Закрыть
                  </Button>
                </div>
              </div>
            ))}
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardHeader title="Лента агентов" />
        <CardBody>
          {(data.feed || []).length === 0 ? (
            <span style={muted}>Пока пусто.</span>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 260, overflowY: "auto", fontSize: 13 }}>
              {(data.feed || []).map((m) => (
                <div key={m.id}>
                  <span style={muted}>{m.ts}</span> <b>{AGENT_LABEL[m.agent] || m.agent}</b>: {m.text}
                </div>
              ))}
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Чат с агентом (директором)" />
        <CardBody>
          <div style={{ maxHeight: 200, overflowY: "auto", fontSize: 13, display: "flex", flexDirection: "column", gap: 4, marginBottom: 8 }}>
            {thread.map((m) => (
              <div key={m.id}>
                <span style={muted}>{m.ts}</span> <b>{AGENT_LABEL[m.agent] || m.agent}</b>: {m.text}
              </div>
            ))}
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <input
              className="input"
              value={chatText}
              onChange={(e) => setChatText(e.target.value)}
              placeholder="Напишите агенту: «запусти всех агентов», «сделай …», «план»…"
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void sendChat();
                }
              }}
            />
            <Button variant="primary" disabled={busy === "chat"} onClick={() => void sendChat()}>
              {busy === "chat" ? "…" : "Отправить"}
            </Button>
          </div>
          {chatReply ? <div style={{ marginTop: 8, fontSize: 13, whiteSpace: "pre-wrap" }}>{chatReply}</div> : null}
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Инструменты агентов" />
        <CardBody>
          {toolErr ? <div style={{ marginBottom: 8, color: "var(--danger, #c4473f)", fontSize: 13 }}>{toolErr}</div> : null}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 8 }}>
            <input
              className="input"
              style={{ maxWidth: 420 }}
              value={pptxPrompt}
              onChange={(e) => setPptxPrompt(e.target.value)}
              placeholder="Тема презентации: «Презентация про лимиты DeepSeek», 8 слайдов…"
            />
            <Button size="sm" disabled={toolBusy === "pptx"} onClick={() => void makePptx()}>
              {toolBusy === "pptx" ? "Собираю…" : "Собрать презентацию (PPTX)"}
            </Button>
            {pptxUrl ? (
              <a href={pptxUrl} target="_blank" rel="noopener noreferrer" style={{ fontSize: 13 }}>
                Скачать .pptx
              </a>
            ) : null}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <input
              className="input"
              style={{ maxWidth: 420 }}
              value={drawPrompt}
              onChange={(e) => setDrawPrompt(e.target.value)}
              placeholder="Что нарисовать: «схема воронки продаж», «постер к запуску»…"
            />
            <Button size="sm" disabled={toolBusy === "draw"} onClick={() => void makeDraw()}>
              {toolBusy === "draw" ? "Рисую…" : "Нарисовать картинку"}
            </Button>
            {drawUrl ? (
              <a href={drawUrl} target="_blank" rel="noopener noreferrer">
                <img src={drawUrl} alt="Картинка" style={{ maxWidth: 220, borderRadius: 8, display: "block" }} />
              </a>
            ) : null}
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
