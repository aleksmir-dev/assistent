// app/core/satellites/front/ui.tsx
//
// Экран «Спутники»: данные из /api/satellites/admin (JSON-ответ в виде таблицы/дамп).

import { useCallback, useEffect, useState } from "react";
import { Button, Card, CardBody, CardHeader, Empty, Loading, call, errorText } from "@neurocad/module-entry";

export function SatellitesScreen() {
  const [data, setData] = useState<unknown>(null);
  const [err, setErr] = useState("");
  const [raw, setRaw] = useState("");

  const load = useCallback(async () => {
    try {
      setErr("");
      const res = await call<unknown>("GET", "/api/satellites/admin");
      setData(res);
      setRaw(JSON.stringify(res, null, 2).slice(0, 6000));
    } catch (e) {
      setErr(errorText(e));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (err) return <Card><CardBody><Empty>{err}</Empty></CardBody></Card>;
  if (data === null) return <Loading label="Загрузка…" />;

  return (
    <Card>
      <CardHeader>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <b>Спутники</b>
          <span style={{ flex: 1 }} />
          <Button onClick={() => void load()}>Обновить</Button>
        </div>
      </CardHeader>
      <CardBody>
        <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, margin: 0 }}>{raw}</pre>
      </CardBody>
    </Card>
  );
}
