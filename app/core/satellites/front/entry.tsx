// app/core/satellites/front/entry.tsx
//
// Экран модуля «Спутники» (/satellites).

import { defineModule } from "@neurocad/module-entry";
import { SatellitesScreen } from "./ui";

export default SatellitesScreen;
defineModule({
  name: "satellites",
  title: "Спутники",
  pages: { "/satellites": SatellitesScreen },
});
