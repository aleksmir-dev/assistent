// app/core/neurocad_billing/front/ui.tsx
//
// Экран «Тарифы»: список тарифов Нейрокад + текущий тариф пользователя + выбор.
// Доступен и гостю (без входа): видит цены и что входит, кнопка «Войти и выбрать»
// ведёт на вход/регистрацию и возвращает обратно на эту страницу.
// API: GET /api/neurocad-billing/tariffs (публично), GET /me, POST /tariff {code}.

import { useCallback, useEffect, useState } from "react";
import { Badge, Button, Card, CardBody, CardHeader, Empty, Loading, call, errorText, useAuth, useLocation, useNavigate } from "@neurocad/module-entry";

type Tariff = {
  code: string;
  title: string;
  period: string;
  price_rub: number;
  markup_pct: number;
  effective_from?: string;
};

/** Что входит в тариф (кратко, для гостя и пользователя). */
const TARIFF_DESC: Record<string, string> = {
  base: "Тариф по умолчанию: доступ к сервису без запросов к ИИ.",
  payg: "Системный ключ модели: платите за токены по факту.",
  daily: "Со своим ключом: токены оплачиваете провайдеру сами.",
  month: "Со своим ключом: токены оплачиваете провайдеру сами.",
};

function fmtRub(v: number): string {
  return `${Number(v || 0).toLocaleString("ru-RU")} ₽`;
}

function periodLabel(period: string): string {
  if (period === "month") return "в месяц";
  if (period === "day") return "в день";
  if (period === "usage") return "по факту расхода";
  return "";
}

function priceText(t: Tariff): string {
  // цены «Дневного»/«Месячного» показываем всегда (даже если price_rub не пришёл) —
  // никаких «0 ₽» и «бесплатно»
  const known: Record<string, string> = { daily: "50 ₽ в день", month: "500 ₽ в месяц" };
  if (t.price_rub > 0) return `${fmtRub(t.price_rub)} ${periodLabel(t.period)}`;
  if (known[t.code]) return known[t.code];
  if (t.period === "usage") return "по факту расхода";
  return "0 ₽ · без запросов к ИИ";
}

export function TariffScreen() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [tariffs, setTariffs] = useState<Tariff[]>([]);
  const [myCode, setMyCode] = useState<string>("");
  const [myUntil, setMyUntil] = useState<string>("");
  const [myActive, setMyActive] = useState<boolean | null>(null);
  const [tokenPrices, setTokenPrices] = useState<Array<{ kind: string; label: string; rubPer1m: number }>>([]);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string>("");

  const load = useCallback(async () => {
    try {
      setErr("");
      const t = await call<{ items: Tariff[] }>("GET", "/api/neurocad-billing/tariffs");
      setTariffs(t.items || []);
      try {
        const tp = await call<{ items: Array<{ kind: string; label: string; rubPer1m: number }> }>(
          "GET",
          "/api/neurocad-billing/token-prices",
        );
        setTokenPrices(tp.items || []);
      } catch {
        /* таблица цен не критична */
      }
      if (user) {
        try {
          const me = await call<{ code: string; until?: string | null; active?: boolean }>("GET", "/api/neurocad-billing/me");
          setMyCode(me.code || "");
          setMyUntil(me.until || "");
          setMyActive(typeof me.active === "boolean" ? me.active : null);
        } catch {
          /* гость или ошибка — покажем без «текущего» */
        }
      }
    } catch (e) {
      setErr(errorText(e));
    }
  }, [user]);

  useEffect(() => {
    void load();
  }, [load]);

  const goLogin = () => {
    try {
      navigate("/login", { state: { from: location.pathname } });
    } catch {
      window.location.assign("/login");
    }
  };

  const choose = useCallback(
    async (code: string) => {
      if (!user) {
        goLogin();
        return;
      }
      setBusy(code);
      setErr("");
      setNotice("");
      try {
        await call("POST", "/api/neurocad-billing/tariff", { code });
        setMyCode(code);
        setNotice("Тариф выбран. Для полного доступа пополните личный счёт.");
      } catch (e) {
        setErr(errorText(e));
      } finally {
        setBusy("");
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user],
  );

  if (err) return <Card><CardBody><Empty>{err}</Empty></CardBody></Card>;
  if (!tariffs.length) return <Loading label="Загрузка тарифов…" />;

  return (
    <div className="stack" style={{ gap: 14 }}>
      <Card>
        <CardHeader>{user ? "Тарифы Нейрокад" : "Тарифы Нейрокад — выберите и начните"}</CardHeader>
        <CardBody>
          {!user ? (
            <div style={{ marginBottom: 12, fontSize: 16 }} className="muted">
              Цены и условия ниже. Чтобы выбрать тариф и оплатить — войдите или зарегистрируйтесь (это займёт минуту).
            </div>
          ) : null}
          {notice ? <div style={{ marginBottom: 10 }}><Badge kind="ok">{notice}</Badge></div> : null}
          <div className="stack-sm">
            {tariffs.map((t) => {
              const active = t.code === myCode;
              const canChoose = true;
              return (
                <div
                  key={t.code}
                  className="row"
                  style={{
                    display: "flex", alignItems: "center", gap: 12, padding: "12px 0",
                    borderBottom: "1px solid var(--line)",
                  }}
                >
                  <div style={{ flex: 1 }}>
                    <div style={{ fontSize: 16 }}>
                      <b>{t.title}</b>{" "}
                      {active ? <Badge>текущий</Badge> : null}
                      {active && myUntil ? (
                        <span className="muted" style={{ fontSize: 16, marginLeft: 8 }}>
                          {myActive === false ? "не активен · " : "действует до "}
                          {(() => {
                            const d = new Date(myUntil.endsWith("Z") || myUntil.includes("+") ? myUntil : `${myUntil}Z`);
                            if (Number.isNaN(d.getTime())) return myUntil;
                            const p2 = (x: number) => String(x).padStart(2, "0");
                            return `${p2(d.getDate())}.${p2(d.getMonth() + 1)}.${d.getFullYear()} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
                          })()}
                        </span>
                      ) : null}
                    </div>
                    <div className="muted" style={{ fontSize: 16 }}>
                      {priceText(t)}
                    </div>
                    {TARIFF_DESC[t.code] ? (
                      <div className="muted" style={{ fontSize: 16 }}>{TARIFF_DESC[t.code]}</div>
                    ) : null}
                  </div>
                  {canChoose && !active ? (
                    <Button style={{ fontSize: 16 }} disabled={busy === t.code} onClick={() => void choose(t.code)}>
                      {busy === t.code ? "…" : user ? "Выбрать" : "Войти и выбрать"}
                    </Button>
                  ) : null}
                </div>
              );
            })}
          </div>
        </CardBody>
      </Card>

      {tokenPrices.length ? (
        <Card>
          <CardHeader>Стоимость токенов</CardHeader>
          <CardBody>
            <div style={{ fontSize: 16 }} className="muted" >
              Системный ключ · тариф «Фактический» · ₽ за 1 млн токенов
            </div>
            <table style={{ marginTop: 10, width: "100%", borderCollapse: "collapse", fontSize: 16 }}>
              <thead>
                <tr>
                  <th style={{ textAlign: "left", padding: "6px 0", fontWeight: 600 }}>Тип токенов</th>
                  <th style={{ textAlign: "right", padding: "6px 0", fontWeight: 600 }}>Цена, ₽ / 1 млн</th>
                </tr>
              </thead>
              <tbody>
                {tokenPrices.map((p) => (
                  <tr key={p.kind} style={{ borderTop: "1px solid var(--line)" }}>
                    <td style={{ padding: "6px 0" }}>{p.label}</td>
                    <td style={{ padding: "6px 0", textAlign: "right" }}>{Number(p.rubPer1m || 0).toFixed(2).replace(".", ",")} ₽</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardBody>
        </Card>
      ) : null}

      {!user ? (
        <Card>
          <CardBody>
            <Button variant="primary" onClick={goLogin}>Войти или зарегистрироваться</Button>
          </CardBody>
        </Card>
      ) : (
        <Card>
          <CardBody>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <Button variant="primary" size="sm" onClick={() => navigate("/billing-count")}>
                Личный счёт и оплата
              </Button>
              <Button size="sm" onClick={() => navigate("/")}>Навигатор</Button>
            </div>
          </CardBody>
        </Card>
      )}
    </div>
  );
}
