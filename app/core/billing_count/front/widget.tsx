// app/core/billing_count/front/widget.tsx
// Виджет «Обзора» (слот overview.widgets): баланс личного счёта.

import { useEffect, useState } from "react";
import { call, errorText } from "@neurocad/module-entry";

type Me = { balance_rub?: number; topped_up_rub?: number; spent_rub?: number };

function fmtRub(v: number | undefined): string {
  return `${Number(v || 0).toLocaleString("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 2 })} ₽`;
}

export function BalanceWidget() {
  const [me, setMe] = useState<Me | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    call<Me>("GET", "/api/billing-count/me")
      .then((res) => alive && setMe(res))
      .catch((e) => alive && setErr(errorText(e)));
    return () => {
      alive = false;
    };
  }, []);

  if (err) return <div className="muted">{err}</div>;
  if (!me) return <div className="muted">Загрузка…</div>;
  return (
    <div className="stack" style={{ gap: 4 }}>
      <div style={{ fontSize: 24, fontWeight: 600 }}>{fmtRub(me.balance_rub)}</div>
      <div className="muted" style={{ fontSize: 12 }}>
        пополнено {fmtRub(me.topped_up_rub)} · потрачено {fmtRub(me.spent_rub)}
      </div>
    </div>
  );
}
