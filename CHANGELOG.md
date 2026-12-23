# Changelog

Notable changes to TolmachEX are listed below. The original Tolmach release notes are preserved in a separate section for historical reference.

## [2.0.0] — 2026-12-23

### New since 1.2.1

- Optional character cards for books and series. Prepare names and grammatical evidence, verify automatically, recheck disputed cases and decide exceptions by hand.
- Review which hints were selected for each draft fragment, including their origin, omissions and dispatch status. Character checks in the review editor can flag possible Russian agreement errors.
- Review proposed glossary changes individually and compare additions with shared terms before saving. Confirmed series details can be inherited across volumes.
- Configure reasoning effort per API profile, translation context size and card verification timeout. Resume saved preparation and distinguish unsent requests from uncertain responses.
- Six-language guide with four walkthroughs. Improved list navigation, progress labels, dark theme contrast and small-window layout.

### 1.2.1 and 2.0.0 in a blind review

**Up to 87.5% fewer grammatical agreement errors.** On 48 scenes from 12 mini-books (2,707 English words), two reviewers counted 8 → 1 and 11 → 2 agreement errors (down 87.5% and 81.8%). Major or critical issues fell from 18 to 7 and from 27 to 17 (down 61.1% and 37%). Both preferred 2.0.0 in 31 scenes and 1.2.1 in 11, with 6 disagreements. The 2.0.0 results come from prerelease beta.17 with curated reference character cards and GPT-6 Luna High. Results are specific to this corpus and do not measure automatic card preparation.

### Fixes and migration

- Selecting the next book as a draft finishes now keeps the new file and preview in place, even if the previous job reports its final progress late.
- The Windows updater uses a short temporary directory name when cleaning up a completed update. This avoids exceeding the Windows path limit when removing long dependency filenames. When updating from 1.2.1, use a short installation path because the first update runs the older updater.
- A single confirmed use of a transferred callsign can receive a position-specific hint. Conflicting owners remain unresolved. Model adherence still requires proofreading.
- Improved handling of EPUB drop caps, language metadata, UTC timestamps and exact terminology. Removed text excerpts from refinement logs and full draft prompts from debug output.
- Upgrade from 1.2.1 after backing up the whole folder. Existing book data and settings are retained. Experimental character databases require separate storage. Historical release names remain supported.

## [1.3.0-beta.17] — контекст перевода, проверка персонажей и EPUB

- Контекст чернового перевода учитывает модель и подключение, предыдущий перевод, глоссарий и место для ответа. Доступны ручная настройка окна и диагностика расчёта. При нехватке места фрагмент можно разделить с сохранением границ глав и прогресса.
- Ожидание служебной команды Ollama при обновлении показателей больше не блокирует отправку фрагмента на перевод.
- Подтверждённые однозначные имена действуют в пределах книги. Для неоднозначных имён и обращений сохраняются локальные ограничения. В редакторе проверки появились местные предупреждения о возможном несогласовании рода в русском тексте.
- Повторные цитаты отделены от существенных вопросов. Добавлены расширенная проверка, сводка изменений и восстановление прежних свидетельств при незавершённой проверке.
- Настраивается ожидание ответа API при проверке персонажей. Доступно продолжение с неотправленных пакетов. Для повторной отправки после неопределённого результата нужен отдельный выбор.
- Уточнены границы латинских терминов и обработка уже выполненных точных замен. Появились предупреждения для связанных названий с разными переводами.
- При извлечении EPUB буквицы соединяются с остальной частью слова. Исправлены пробел после начального тире русских реплик и язык экспортируемой книги.
- Для испытания распакуйте архив в новую папку. Экспериментальные карточки предыдущих бет не мигрируют.

## [1.3.0-beta.16] — грамматика персонажей и повторная проверка

- Согласование, число и местоимения задаются для книги и серии. Имена, звания и цитаты сохраняют привязку к оригиналу. В книге можно отключить свойство или указать исключение.
- При сверке с серией можно перенести утверждённые дополнения по отдельности и сразу для всех карточек. Замена заполненных полей требует выбора и подтверждения. Проверяются связь с персонажем и совместимость грамматики.
- Автоматическая проверка различает ошибочно приписанное наблюдение и противоречивые свидетельства. Команда «Перепроверить спорные» обрабатывает оставшиеся случаи, сохраняет прогресс и утверждает безопасные дополнения в книге.
- Настройка усилия рассуждения действует в пяти операциях проверки через API. Для моделей персонажей отдельно выбирается источник. Подпись внешней модели ведёт к настройкам.
- Используйте чистую распаковку. Карточки предыдущих тестовых версий не мигрируют. Существующие установки остаются в своих папках.

## [1.3.0-beta.15] — персонажи в переводе

- Исправлен отбор одобренных коротких имён, для которых в книге есть локальная цитата. Сохранены ограничения для тёзок, скрытых личностей и временных свойств. При нехватке места первыми получают подсказки персонажи с явным именем.
- Проверка учитывает принадлежность цитаты и область действия каждого свойства. Совместимое подмножество местоимений сохраняет уже принятый набор. Можно разобрать отдельное свидетельство и получить рекомендацию по сохранённому черновику.
- В карточках видны действующие значения и их источники. Для связанного персонажа действует канон серии, в указанной области действует явное исключение книги. Дополнения в серию записываются после просмотра.
- В окне «Персонажи в переводе» можно проверить блок подсказок чернового перевода, причины исключения, ответы, ошибки, кэш и попытки с неизвестным результатом. Восстановленные сведения отмечены отдельно.
- При возобновлении и повторной проверке сохраняется исходный порядок терминов. Обновлены подписи на шести языках и инструкция Portable.

## [1.3.0-beta.14] — каталог персонажей книги

- Подготовка сохраняет наблюдения отдельно от проектов и сопоставляет варианты имени по всей книге. После паузы используются сохранённые наблюдения.
- При проверке крупного проекта все части рассматриваются вместе. Спорные упоминания, согласование, число и местоимения проверяются отдельно.
- В карточках и отчётах видны причины отложенных решений. Должности и обращения учитываются в пределах подтверждённого фрагмента.
- Сохранены формат утверждённых карточек, снимки переводов и обе доработки терминологии beta.13.

## [1.3.0-beta.13] — выборочная проверка терминологии

- Обновление общего глоссария показывает конфликты с подсветкой изменённых полей. Совпадения учтены в сводке, новые термины вынесены в отдельный сворачиваемый список.
- Предложения автопроверки можно принять выборочно. Связанные правки одного термина выбираются вместе, примечания остаются у своих строк. Общий глоссарий обновляется только отдельной командой.
- Обновлены подписи и справка на шести языках.

## [1.3.0-beta.12] — восстановление связи и остановка подготовки терминологии

- Таймер работает независимо от опроса. При потере связи окно показывает последнее известное состояние и повторяет запрос статуса. Время ожидания локального ответа о состоянии или остановке ограничено десятью секундами.
- Команду остановки можно повторить для той же задачи. После подтверждения программа сохраняет проверенный ответ и завершает работу до следующего пакета. Паузы между попытками прерываются при остановке.
- При неопределённом исходе платного запроса подготовки требуется явное продолжение. Программа предупреждает о возможной повторной оплате. Конфликт HTTP 409 от провайдера получил отдельное сообщение. Правила повторов перевода и обработки персонажей сохранены.
- После подтверждения закрытия Portable ждёт безопасной остановки. Повторное нажатие × позволяет выйти с предупреждением о возможной потере текущего ответа. Подтверждённые контрольные точки сохраняются.
- Журнал фиксирует начало и длительность запросов, категорию сетевой ошибки, потерю и восстановление связи, принятие остановки и завершение работы. Схема базы и формат контрольных точек прежние.

## [1.3.0-beta.11] — грамматика персонажей в книге и серии

- Подтверждённое устойчивое согласование, число и местоимения действуют с начала книги. Ручное принятие проекта и автоматическая проверка используют общие правила. Цитаты остаются привязанными к оригиналу.
- В обычном редакторе можно изменить область ранее ограниченного свойства. Сохранённые карточки остаются прежними до явной правки.
- Для новых переводов область действия сама по себе больше не заменяет значение серии. При явном нейтральном исключении подсказка не раскрывает род через английские местоимения.
- Проверяющая модель получает указание отвечать только по запрошенным проектам. Проверка идентификаторов сохранена.
- Формат базы остался прежним. Начатые переводы продолжают использовать исходные снимки.

## [1.3.0-beta.10] — карточки книги и общий канон серии

- Работа с книгой, оригиналом, проверкой и связями собрана на главной странице. В менеджере остались общие карточки с поиском, фильтрами, сортировкой и закрываемым редактором.
- Проверка связывает возвращающихся персонажей при достаточных свидетельствах. Неоднозначные совпадения и отдельные спорные цитаты можно разобрать по очереди.
- Сравнение показывает смысловые различия. Перенос использует те же правила, защищает ручные значения и сообщает, какие изменения сохранены.
- Поддержаны локальные исключения с областью действия. Исправлены происхождение данных при повторном импорте, снятие связей при удалении общей карточки и подтверждение замены переводов терминов.
- Обновлены шесть локализаций. Схема данных 10 сохраняет задания beta.9. Уже начатые переводы продолжают использовать свои снимки.

## [1.3.0-beta.9] — Управление карточками

На главной странице откройте утверждённую карточку книги и нажмите «Добавить в Общий глоссарий» или «Обновить общую карточку». Для всей книги нажмите «Обновить общие карточки». Фильтр списка не ограничивает перенос. Сохраните изменения перед переносом.

В Менеджере глоссариев выберите глоссарий серии и откройте «Персонажи». Для новой общей карточки книга не нужна. Нажмите имя для редактирования. Варианты имени вводятся по одному в строке. Чтобы убрать вариант, удалите его строку и сохраните карточку. Перевод имени хранится в терминах. При переименовании или удалении карточки старый термин остаётся доступен.

## [1.3.0-beta.8] — карточки персонажей и индекс имён

- Подготовка ведёт общий для книги индекс личностей и вариантов имени. Повторы одного свойства ограничены, новые обозначения и противоречия учитываются до конца книги.
- Проверка принимает решение по персонажу. Совместимые местоимения объединяются, а спорные сведения допускают отдельное решение. Обычные местоимения исключены из списка личностей. Биологический пол не требуется для согласования.
- Для подготовки и проверки можно независимо выбрать Ollama или API. Проверка целиком на локальных моделях доступна с главной страницы. Для внешних обращений сохранено явное подтверждение.
- Схема 9 отделяет предыдущие экспериментальные задания от новых. Сохраняются ручные изменения, канон серии и снимки активных переводов.
- Инструкция в portable/BETA_RU.md. Результаты реальных моделей, воспроизведения ответов и испытаний на длинных текстах в TolmachEX-beta.8-results.md.

## [1.3.0-beta.7] — контекстная проверка персонажей

- Модель проверки получает связанные проекты, соседние предложения и короткие ссылки на доказательства. Может исправить наблюдение, обосновать тождество и предложить недостающую грамматику.
- Палитра карточек объединяет подтверждённую запись с её ожидающими дополнениями по установленной связи. Одноимённые независимые личности сохраняют свои строки.

## [1.3.0-beta.6] — восстановление проверки карточек

- Ответ проверяющей модели сохраняется до разбора. Отчёт показывает, какие решения применены и какие требуют проверки. Сохранённые решения можно обработать локально.
- В запросах связанные проекты получают общий контекст с адресными ссылками на доказательства. Повторный запуск показывает число необходимых запросов.

## [1.3.0-beta.5] — проверка проектов персонажей

- Отдельная команда использует модель и ключ проверки глоссария для проверки доказательств, исправления и утверждения локальных карточек. Перед отправкой показываются объём проверки и число запросов.
- Проверка имеет собственные контрольные точки, отчёт и отмену с защитой последующих изменений. Спорные сведения остаются на проверке.
- Миграция со страховочной копией удаляет поля характера и манеры речи. Сохраняются грамматика, обращения, канонические имена и исходные снимки переводов.

## [1.3.0-beta.4] — закрытая Windows Portable-сборка

- Внешняя подготовка карточек и разбор спорных связей используют собственные схемы ответа и настройки подготовки глоссария. В журнале сохраняются этап, длительность, результат запроса и переданные провайдером сведения о расходе.
- Причина остановки видна рядом с прогрессом. При неизвестном результате повторная отправка требует решения пользователя. После тайм-аута или обрезанного ответа можно повторить проблемный пакет двумя меньшими запросами.
- Переключатель карточек в заголовке сохраняет выбор. Обе панели прогресса показывают одну серверную задачу.

## [1.3.0-beta.3] — закрытая Windows Portable-сборка

- Подготовка персонажей запрашивает у модели личности, альтернативные обозначения и доказательства в том же проходе по книге. Карточки можно редактировать и утверждать по отдельности и группой.
- Главная панель объединяет выбор Общего глоссария, терминологию, карточки и прогресс подготовки. Для рекомендаций по спорным связям предусмотрен отдельный запуск.
- Контекстные обозначения и подтверждённые сведения сохраняют привязку к источнику. Утверждение в книге сохраняет коллекцию серии.

## [1.3.0-beta.2] — закрытая Windows Portable-сборка

- Подготовка терминологии заполняет сохранённый пустой черновик книги. Изменения, внесённые во время подготовки, имеют приоритет.
- Поле Общего глоссария получило отдельную строку. На главной странице доступны независимые команды подготовки терминологии и персонажей, состояние просмотра книги и число предложений на проверку.

## [1.3.0-beta.1] — закрытая Windows Portable-сборка

- Добавлены ручные карточки книги и связанная с Общим глоссарием коллекция серии.
- Подготовка читает весь оригинал и предлагает сведения с цитатами для проверки и исправления. Пользователь выбирает модель в настройках подготовки глоссария.
- Перевод и доработка могут использовать неизменяемый снимок подтверждённых сведений. Доступны проверка затронутых фрагментов, синхронизация и обмен с предпросмотром.
- Сборка предназначена для практического тестирования в отдельной папке. Формальная литературная приёмка открыта.

## [1.2.1] — 2026-12-11

### Reliability and stability improvements

- Improved validation of structured API responses and added bounded retries for malformed glossary responses and temporary network failures.
- Improved glossary progress recovery, terminology consistency, entity resolution, and detection of conflicting translations across batches.
- Fixed reasoning effort settings for external API providers and improved persistence of translation, refinement, and automatic review results.
- Fixed restoration of background task state and glossary results when navigating between application pages.
- Improved stream reconnection and prevented duplicate API requests after navigation, pause, resume, or a temporary connection loss.
- Improved diagnostic logging and error reporting so local connection interruptions are distinguished from provider errors.

## [1.2.0] — 2026-12-10

### What's New

- Redesigned the Settings page with unified controls for saving and discarding changes.
- Added optional secure API key storage using Windows DPAPI, eliminating the need to re-enter saved keys after restarting the application.
- Minor cosmetic improvements and UI refinements.

## [1.1.2] — 2026-12-10

- Minor bug fixes.

## [1.1.1] — 2026-12-10

- Fixed the Current Job sidebar instructions in Russian, Spanish, French, Chinese, and Arabic so **UPLOAD**, **PREPARE**, and **START** match the translated interface buttons. The Arabic upload instruction now uses the correct button label.
- Reused the existing button localization keys in the instructions, keeping their names synchronized when the interface language changes. The English instructions remain unchanged.

## [1.1] — 2026-12-10

- Added complete interface localization in the six official United Nations languages: English, Arabic, Chinese, French, Russian, and Spanish. The Arabic interface supports right-to-left layout throughout the application.
- Added an automatic background check for newer stable releases when the Windows Portable application starts.
- Added an in-app release dialog with release notes, download size, progress, and cancellation. The app verifies the full archive and its GitHub SHA-256 asset digest before preparing installation.
- Added an external Windows updater that replaces application files after TolmachEX closes, tests the new startup, and restores the previous application when installation or startup fails.
- Preserve Portable settings, window state, SQLite databases and journals during updates. Keep downloaded models, glossary and translation files, components, and logs in the application folder. API keys remain scoped to the current session.
- Set the product version in one source shared by the interface, launcher, window title, build, and portable archive.

## [1.0.1] — 2026-12-09

- Fixed Windows downloads failing to start after Explorer preserved Mark of the Web on the bundled .NET assemblies. The dedicated embedded desktop host enables loading the managed libraries shipped with the application without changing Windows security settings or removing file-origin markers.
- TolmachEX no longer requires a running Ollama server to open the desktop app, Settings, Glossary Manager, or configure and use Custom API for glossary preparation and translation. Local model routes report Ollama availability directly, the model list returns a clear empty state when it is unavailable, and unused health checks and retries no longer delay API workflows.
- Local Ollama models remain available. Operations that require a local model report when Ollama cannot be reached.
- Added the Windows x64 Portable distribution and ZIP filename for v1.0.1.

## [1.0.0] — 2026-12-09

- First stable TolmachEX Windows 11 x64 Portable release, with independent Custom API configuration, shared glossaries, optional components, and a dedicated desktop window.

## Original Tolmach release history

These entries describe upstream Tolmach releases by KazKozDev.

### [3.2.0] — 2026-10-08

- **The app now answers on this computer only.** It used to listen on every network interface with cross-origin access open, so any device on the same network — and any web page open in your own browser — could read stored books and delete jobs; there is no login to stop them. It now binds to `127.0.0.1`, refuses requests from other origins and under other host names, and no longer depends on Flask-CORS. Set `HOST=0.0.0.0` if you do want to reach it from another machine.
- Added a **Refinement mode** setting for **CONTINUE**: apply verified fixes automatically (the default), *Suggest only* — every proposed fix waits in the Review desk and nothing is written into the text without you, or *Skip refinement* — the draft becomes the final text without a model call (#27).
- Review desk has a **Restore draft** button that puts a chunk's draft back into Final.
- Fixed **CONTINUE** staying greyed out over a finished draft until the page was reloaded. A tab could open a second reader on its own job, which split the job's progress events and disabled the button; and when the progress stream died — the laptop slept, a connection dropped — nothing updated the page once the job finished on its own. There is now one stream per tab, and the history poll brings the workspace up to date (#31).
- Added **shared glossaries**: name one above the glossary and the entries you approve carry over to the next document in the same language pair — the next chapter of a novel, say. **PREPARE** fills in the saved entry for every name it finds in the new text and lists those last; names that do not occur in the text are not added. **START** saves the approved list back under that name, and any entry can be ticked to keep it out; the ticks are remembered with the document (#28).
- Added **Turkish** as a source and target language. A Turkish `.txt` that is not UTF-8 is read as Windows-1254, so ğ, ı and ş survive. The check that catches a paragraph left in the source language has no Turkish word list yet, so for a Turkish source it relies on the comparison against the source text alone, as it does for Chinese and Japanese (#30).

### [3.1.0] — 2026-10-02

- Changed the license from MIT to AGPL-3.0-only.
- Added DOCX upload. Heading 1 sections become chapters when the document has them.
- PDF uploads keep chapter breaks when the file has bookmarks or detectable headings.
- A long Start run keeps going when the browser tab is closed, and **Resume** in History continues from the last finished chunk after an interrupt or a server restart.
- Review desk can hand proposed fixes to the configured cloud provider: **Review chunk automatically** decides apply or keep for one chunk and saves it, and **Review all automatically** does the same for every open chunk. The provider can only accept or decline the fixes already proposed; it cannot rewrite a chunk.
- Fixed CONTINUE staying disabled after the draft translation finished.
- The failed-translations list loads while Ollama is stopped.
- Fixed paragraphs left in the source language. The review pass has its own `untranslated` category — reported and patched at any severity, because whether a passage is translated is not a matter of degree — and a chunk that is still written in the source language is now named to the reviewer outright, since an untranslated paragraph does not look wrong when it is printed under its own source. Guards refuse a replacement that reproduces the source text, paraphrases it back into the source language, puts a source word back as a glossary rendering, or collapses a long span to a fraction of its length; the length guard now compares across scripts, so a correct Chinese rendering of a paragraph is not mistaken for a deletion.
- Fixed paragraphs printed twice in the refined text. A reported error whose replacement restates the passage that follows its span — a five-sentence paragraph, then the same five sentences — is refused, as is an `omission`/`addition`/`terminology`/`consistency` patch that together covers more than a quarter of the draft, which is a rewrite wearing a category's clothes and now goes to the verifier like any other. The guard that refuses a source word put back as a rendering now stands down for a name the glossary agreed to, so `Rom => Rom` and an English name kept in a French page are no longer dropped as the very mistake it prevents. Refused edits are counted per reason and reported in the chunk log and the Refinement panel. A span the reviewer reported that is not in the draft at all is counted too, under `span not in draft`, so a chunk whose whole review answer missed the text no longer reads as "0 found".
- The language guard is tuned against its measurements rather than one book: the bar sits above the worst false positive observed on the French corpus, words shared between a source language and the language it is translated into are no longer markers, and the Spanish, Italian, Portuguese and Russian marker lists were brought up to a size where a genuine untranslated passage is actually caught in them. Chinese and Japanese have no entry at all, because a word list cannot be read out of text with no spaces. A Chinese or Japanese source is still covered once the reviewer has proposed a replacement — the run check compares that replacement against the source and needs no word boundaries — but the pass cannot name such a chunk as untranslated by itself, since detecting that is exactly what the word list is for. A run where source and target are the same language stands every one of these guards down.
- **Copy frontier prompt** now names the book from the file's own title and author metadata and adds a second task asking the model to research the lore and propose a `{note}` where it is certain. A TXT or DOCX upload carries no title or author, so it says the book is unknown and lets the model identify the work from the entries rather than guess from the filename. **Verify automatically** is unchanged and still never sees a note.
- Added an optional per-term glossary note: `Rom => Rom | inflectable {c'est un garçon}`. A note is free text for what the author knows that the book does not state outright — the gender of a name, an ambiguity in the original — and it reaches the Translation and Refinement prompts. Notes are never sent to an external verifier and can never be changed or invented by one. Only `exact` remains deterministically checkable; a note is guidance, not a rule. Editing a note retires the cached chunks, since it changes the prompt.
- Added PDF upload beside TXT and EPUB. A PDF is read as text only: running heads and page numbers are removed and printed lines are rejoined into paragraphs, after which it follows the same path as a TXT book. A scanned PDF with no text layer is refused instead of translated as an empty book.
- **Prepare reports progress and any running job can be paused.** The glossary scan used to hold the browser on a blank screen until it finished. It now streams its four stages into the job rail — extracting names, resolving which source forms name one entity, proposing target renderings, checking for rendering conflicts — weighted so the bar advances smoothly instead of jumping, and it reports each batch of the scan as it goes. A Pause button beside the bar suspends Prepare, Start, or Continue at its next chunk or batch boundary, which releases the GPU without persisting anything: no state is written while a job is paused, so stopping the process then simply loses the chunk that had not been saved yet. Resuming continues from that boundary. The button works with Ollama stopped, because it controls a worker that is already running and not a request that needs the service.
- `/prepare` answers with a Server-Sent Events stream instead of a single JSON object, so that it can report progress. This changes the route's contract: the glossary arrives in the event whose `stage` is `completed`, and a failure arrives as an event carrying `error` on an otherwise successful response, where a Stage 0 failure used to be an HTTP 503 with the message in the body. `index.html` was updated to match.

### [3.0.1] — 2026-07-29

- Kept source preview and document glossary storage available when Ollama is stopped.
- Made the test suite portable across Linux, macOS, and Windows.
- Published the verified 3.0 release after the complete CI matrix passed.

### [3.0.0] — 2026-07-29

- Rebuilt the application around the **Prepare → Start → Continue** workflow.
- Added document-specific glossary preparation and optional external verification.
- Added guarded refinement with located patches and a separate verifier.
- Added Review desk with aligned Source, Draft, and Final text.
- Added document-level and model-based quality checks.
- Added persistent jobs, glossary drafts, review state, and translation cache.
- Added TXT and EPUB input with TXT, PDF, and EPUB export.
- Added the cross-platform `launch.py` bootstrap, macOS/Linux installer, new README, and GIF demo.

### [2.1.0] — 2026-01-21

- Preserved the modular v2 application, Windows tray app, Docker build, CI workflow, and contributed security and stability fixes.

### [2.0.0] — 2025-10-04

- Completed the earlier project rewrite and modular architecture.

[1.2.0]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.2.0
[1.2.1]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.2.1
[1.1.2]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.1.2
[1.1.1]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.1.1
[1.1]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.1
[1.0.1]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.0.1
[1.0.0]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v1.0
[3.2.0]: https://github.com/KazKozDev/book-translator/releases/tag/v3.2.0
[3.1.0]: https://github.com/KazKozDev/book-translator/releases/tag/v3.1.0
[3.0.1]: https://github.com/KazKozDev/book-translator/releases/tag/v3.0.1
[3.0.0]: https://github.com/KazKozDev/book-translator/releases/tag/v3.0.0
[2.1.0]: https://github.com/KazKozDev/book-translator/releases/tag/v2.1.0
[2.0.0]: https://github.com/KazKozDev/book-translator/releases/tag/v2.0.0

[2.0.0]: https://github.com/Zeeksun/TolmachEX-API-Translate/releases/tag/v2.0.0
