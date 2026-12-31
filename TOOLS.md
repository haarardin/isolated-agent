# Инструменты для isolated-agent

Выберите инструмент под задачу. Этот каталог ничего не устанавливает. Состав образа и список MCP зависят от профиля установки.

## Что уже подключено

На хосте в каталоге isolated-agent выполните `make deps-plan`. Команда показывает план установки и регистрации MCP. В работающем контейнере проверьте доступность инструментов через `make doctor` на хосте и `/mcp` в Codex.

В [стандартном профиле](dependencies/dependencies.toml) включён Codex, OpenCode отключён. Если есть `dependencies/local.toml`, он целиком заменяет стандартный профиль. Плагины и навыки, добавленные вручную в клиенте, проверяйте отдельно.

## Инструменты для кода и контекста

| Задача | Инструмент | Как подключить или проверить |
| --- | --- | --- |
| Найти определение метода, его реализации и места вызова | [Serena](https://github.com/oraios/serena) · MCP | Выберите Serena в `make setup` или изучите [профиль Go + Serena](dependencies/examples/go-serena.toml). Для нескольких репозиториев см. [настройку Serena](docs/serena.md). |
| Сократить вывод тестов, сборки и Git | [RTK](https://github.com/rtk-ai/rtk) · CLI | Добавьте CLI в локальный профиль. В контейнере выполните `rtk git status` в репозитории и `rtk gain` для просмотра статистики. |
| Искать нужные фрагменты в больших логах и результатах команд | [Context Mode](https://github.com/mksglu/context-mode) · MCP | Подключите сервер по инструкции для своего клиента. Для Codex проверьте `/mcp` и выполните `context-mode doctor` в контейнере. |
| Проследить связи между модулями и функциями | [Graphify](https://github.com/Graphify-Labs/graphify) · CLI и MCP | Для локального графа установите `graphifyy[mcp]`, выполните `graphify extract . --code-only` в выбранном репозитории и зарегистрируйте `graphify-mcp` с абсолютным путём к `graphify-out/graph.json` внутри контейнера. |

Для Graphify выбирайте каталог исходников. Если в общем рабочем каталоге лежат данные агента или учётные данные Git, исключите их из индексации. После изменения кода обновите граф и проверьте важные связи по исходникам.

## Навыки и плагины

| Задача | Где посмотреть | Как попробовать |
| --- | --- | --- |
| Сократить объём изменений и провести ревью | [Ponytail](https://github.com/DietrichGebert/ponytail/blob/main/INSTALL.md) | Выберите инструкцию для Codex или отдельный [навык](https://github.com/DietrichGebert/ponytail/tree/main/skills/ponytail). Перед включением плагина проверьте его хуки. |
| Разбить задачу на шаги, написать тесты и проверить реализацию | [Superpowers](https://github.com/obra/superpowers) | Изучите процесс работы и выберите способ установки для своего клиента. |
| Найти готовый навык | [OpenAI Skills](https://github.com/openai/skills) · [Anthropic Skills](https://github.com/anthropics/skills) | Проверьте инструкции, скрипты и зависимости конкретного навыка перед подключением. |
| Создать собственный навык | [Agent Skills](https://github.com/agentskills/agentskills) | Используйте спецификацию формата и примеры для своего `SKILL.md`. |

Для [Codex](https://developers.openai.com/codex/skills/) поместите каталог выбранного навыка в `.agents/skills/` нужного репозитория. Например, для `.agents/skills/go-review/SKILL.md` с именем `go-review` откройте Codex из этого репозитория и вызовите `$go-review`. Для этого отдельный MCP не нужен.

## Как изменить профиль

1. Сохраните копию `dependencies/local.toml`, если он существует. Переносите из примеров только нужные разделы.
2. Добавьте инструмент по [формату зависимостей](docs/dependencies.md). Для CLI используйте `[[agent_tools]]` с `kind = "cli"`, для MCP — `kind = "mcp"`. Для локального сервера внутри образа выберите `placement = "embedded"`. Установка исполняемого файла и регистрация MCP задаются отдельно.
3. Проверьте профиль и примените изменения на хосте из каталога isolated-agent.

```bash
make deps-validate
make deps-plan
make build-project
make recreate-agent
make doctor
```

Эти команды нужны при изменении профиля образа. Для добавления одного файла `SKILL.md` в рабочий репозиторий пересборка не требуется.

[Вернуться к инструкции по установке](README.md#quick-start)
