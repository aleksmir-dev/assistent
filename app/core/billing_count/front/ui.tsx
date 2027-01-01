// app/core/billing_count/front/ui.tsx
//
// Экран «Личный счёт»: баланс, пополнение (ЮKassa), история платежей и операций.
// API: GET /api/billing-count/me, POST /api/payment-youkassa/create,
//      GET /api/payment-youkassa/my.

import { useCallback, useEffect, useState } from "react";
import { Button, Card, CardBody, CardHeader, Empty, Field, Loading, call, errorText } from "@neurocad/module-entry";

type Operation = {
  id: number;
  ts: string;
  kind: string;
  service: string;
  amountRub: number;
  balanceRub: number;
  description: string;
};

type Me = {
  balanceRub?: number;
  toppedUpRub?: number;
  spentRub?: number;
  operations?: Operation[];
};

type PayRow = {
  id: number;
  amount?: number;
  status?: string;
  createdAt?: string;
};

function fmtRub(v: number | undefined): string {
  return `${Number(v || 0).toLocaleString("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 2 })} ₽`;
}

const PRESETS = [100, 500, 1000, 3000];

export function CountScreen() {
  const [me, setMe] = useState<Me | null>(null);
  const [payments, setPayments] = useState<PayRow[]>([]);
  const [err, setErr] = useState("");
  const [amount, setAmount] = useState("500");
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      setErr("");
      const [m, p] = await Promise.all([
        call<Me>("GET", "/api/billing-count/me"),
        call<PayRow[]>("GET", "/api/payment-youkassa/my").catch(() => []),
      ]);
      setMe(m);
      setPayments(Array.isArray(p) ? p : []);
    } catch (e) {
      setErr(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const topup = async () => {
    const n = Math.round(Number(String(amount).replace(",", ".")));
    if (!Number.isFinite(n) || n < 10 || n > 20000) {
      setNotice("Сумма пополнения — от 10 до 20 000 ₽");
      return;
    }
    setBusy("topup");
    setNotice("");
    try {
      const res = await call<{ pay_url?: string; payUrl?: string; payment_id?: number }>("POST", "/api/payment-youkassa/create", {
        body: { provider: "yookassa", amount: n },
      });
      const url = res?.payUrl || res?.pay_url || "";
      if (url) {
        window.location.assign(url);
        return;
      }
      setNotice("Платёж создан, но ссылка на оплату не получена — попробуйте ещё раз.");
      void load();
    } catch (e) {
      setNotice(errorText(e));
    } finally {
      setBusy("");
    }
  };

  if (err) return <Card><CardBody><Empty>{err}</Empty></CardBody></Card>;
  if (me === null) return <Loading label="Загрузка…" />;

  const ops = me.operations || [];

  return (
    <div className="stack" style={{ gap: 14 }}>
      <Card>
        <CardHeader>
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <b>Личный счёт</b>
            <span style={{ flex: 1 }} />
            <Button onClick={() => void load()}>Обновить</Button>
          </div>
        </CardHeader>
        <CardBody>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "flex-end" }}>
            <div>
              <div className="muted" style={{ fontSize: 13 }}>Остаток на счёте</div>
              <div style={{ fontSize: 32, fontWeight: 700, lineHeight: 1.2 }}>{fmtRub(me.balanceRub)}</div>
            </div>
            <div className="muted" style={{ fontSize: 14 }}>
              пополнено: {fmtRub(me.toppedUpRub)} · потрачено: {fmtRub(me.spentRub)}
            </div>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader>
          <div style={{ fontWeight: 700 }}>Пополнить счёт</div>
        </CardHeader>
        <CardBody>
          <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
            <Field label="Сумма, ₽">
              <input
                type="number"
                min={10}
                max={20000}
                step={10}
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                style={{ width: 140, fontSize: 16, padding: "8px 10px" }}
              />
            </Field>
            <Button variant="primary" loading={busy === "topup"} onClick={() => void topup()}>
              Пополнить счёт
            </Button>
          </div>
          <div className="row" style={{ gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            {PRESETS.map((p) => (
              <Button key={p} size="sm" onClick={() => setAmount(String(p))}>
                {p} ₽
              </Button>
            ))}
          </div>
          <div className="muted" style={{ marginTop: 8, fontSize: 14 }}>
            Оплата через ЮKassa (карта, СБП). После оплаты деньги зачисляются на счёт, чек приходит на почту.
          </div>
          {notice ? <div style={{ marginTop: 8 }}>{notice}</div> : null}
        </CardBody>
      </Card>

      {payments.length ? (
        <Card>
          <CardHeader>
            <div style={{ fontWeight: 700 }}>Платежи</div>
          </CardHeader>
          <CardBody>
            {payments.map((p) => (
              <div key={p.id} className="row" style={{ gap: 12, padding: "6px 0", borderBottom: "1px solid var(--line)" }}>
                <span style={{ minWidth: 90 }}>{p.createdAt || "—"}</span>
                <b>{fmtRub(p.amount)}</b>
                <span className="muted">{p.status || ""}</span>
              </div>
            ))}
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <div style={{ fontWeight: 700 }}>История операций</div>
        </CardHeader>
        <CardBody>
          {ops.length === 0 ? (
            <div className="muted">Операций пока нет.</div>
          ) : (
            ops.map((o) => (
              <div key={o.id} className="row" style={{ gap: 12, padding: "6px 0", borderBottom: "1px solid var(--line)", flexWrap: "wrap" }}>
                <span style={{ minWidth: 140 }} className="muted">{o.ts}</span>
                <span style={{ minWidth: 100, fontWeight: 600, color: o.amountRub < 0 ? "#b91c1c" : "#15803d" }}>
                  {o.amountRub > 0 ? "+" : ""}{fmtRub(o.amountRub)}
                </span>
                <span style={{ flex: 1 }}>{o.description}</span>
                <span className="muted" style={{ minWidth: 110, textAlign: "right" }}>{fmtRub(o.balanceRub)}</span>
              </div>
            ))
          )}
        </CardBody>
      </Card>
    </div>
  );
}
