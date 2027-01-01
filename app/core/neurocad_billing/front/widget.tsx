// app/core/neurocad_billing/front/widget.tsx
// Виджет «Обзора» (слот overview.widgets): текущий тариф пользователя.

import { useEffect, useState } from "react";
import { Badge, call, errorText } from "@neurocad/module-entry";

type Tariff = {
  code: string;
  title: string;
  period: string;
  price_rub: number;
  markup_pct: number;
};

function fmtRub(v: number): string {
  return `${Number(v || 0).toLocaleString("ru-RU")} ₽`;
}

export function TariffWidget() {
  const [tariffs, setTariffs] = useState<Tariff[]>([]);
  const [myCode, setMyCode] = useState<string>("");
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const t = await call<{ items: Tariff[] }>("GET", "/api/neurocad-billing/tariffs");
        const me = await call<{ code: string }>("GET", "/api/neurocad-billing/me");
        if (!alive) return;
        setTariffs(t.items || []);
        setMyCode(me.code || "");
      } catch (e) {
        if (alive) setErr(errorText(e));
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  if (err) return <div className="muted">{err}</div>;
  const cur = tariffs.find((t) => t.code === myCode) || null;
  if (!cur) return <div className="muted">Тариф не выбран.</div>;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="row" style={{ gap: 8 }}>
        <Badge kind="accent">{cur.title}</Badge>
        <span className="muted">
          {cur.price_rub > 0 ? `${fmtRub(cur.price_rub)}` : "0 ₽"}
          {cur.period === "month" ? " / мес" : cur.period === "day" ? " / день" : ""}
        </span>
      </div>
    </div>
  );
}
