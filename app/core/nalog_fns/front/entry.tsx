// app/core/nalog/front/entry.tsx
//
// Экран модуля «Чеки «Мой налог»» (/nalog).

import { defineModule } from "@neurocad/module-entry";
import { NalogScreen } from "./ui";

export default NalogScreen;
defineModule({
  name: "nalog",
  title: "Чеки «Мой налог»",
  pages: { "/nalog": NalogScreen },
});
