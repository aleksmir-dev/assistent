// app/core/mail/front/entry.tsx
//
// Экран модуля «Почта» (/mail).

import { defineModule } from "@neurocad/module-entry";
import { MailScreen } from "./ui";

export default MailScreen;
defineModule({
  name: "mail",
  title: "Почта",
  pages: { "/mail": MailScreen },
});
