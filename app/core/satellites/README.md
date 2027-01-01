# module-satellites

Модуль **neurocad-dev**: Сайты-спутники — Доступность, sitemap, статьи, посещения доменов-спутников.

## Установка в проект

Папка модуля живёт в `app/core/satellites`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-satellites.git app/core/satellites
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version satellites --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
