// app/core/autodev/front/entry.tsx
//
// Экран модуля «Авторазвитие» (/autodev).

import { defineModule } from "@neurocad/module-entry";
import { AutoDevScreen } from "./ui";

export default AutoDevScreen;
defineModule({
  name: "autodev",
  title: "Авторазвитие",
  pages: { "/autodev": AutoDevScreen },
});
