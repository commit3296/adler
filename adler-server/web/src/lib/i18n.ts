import { createSignal } from "solid-js";

export type Locale = "en" | "ru";
const localeKey = "adler.locale.v1";

function readLocale(): Locale {
    try { return localStorage.getItem(localeKey) === "ru" ? "ru" : "en"; }
    catch { return "en"; }
}

const [language, setLanguage] = createSignal<Locale>(readLocale());
export const locale = language;

export function chooseLanguage(next: string) {
    const value = next === "ru" ? "ru" : "en";
    setLanguage(value);
    try { localStorage.setItem(localeKey, value); }
    catch { /* The in-memory selection still works. */ }
}

// A tuple keeps each translation next to its English fallback. Type checking
// requires both slots for every key. Machine fields never pass through here.
export const messages = {
    language: ["Language", "Язык"],
    history: ["History", "История"],
    filters: ["Filters", "Фильтры"],
    shortcuts: ["Keyboard shortcuts", "Горячие клавиши"],
    access: ["Access", "Доступ"],
    about: ["About", "О проекте"],
    close: ["Close", "Закрыть"],
    searchTitle: ["OSINT username search", "Поиск по имени пользователя"],
    single: ["Single", "Одно имя"],
    batch: ["Batch", "Список"],
    names: ["Usernames", "Имена пользователей"],
    run: ["to run", "для запуска"],
    username: ["username", "имя пользователя"],
    onePerLine: ["one username per line", "по одному имени в строке"],
    scan: ["Scan", "Проверить"],
    advanced: ["Advanced filters", "Настроить фильтры"],
    loading: ["Loading…", "Загрузка…"],
    notFound: ["Not found", "Не найдено"],
    scanMissing: ["Scan not found", "Проверка не найдена"],
    diffMissing: ["Comparison not found", "Сравнение не найдено"],
    pageMissing: ["Page not found", "Страница не найдена"],
    scanMissingHint: ["No saved scan with this ID. Older records may have been removed.", "Такой записи нет в истории. Старые записи могли быть удалены."],
    diffMissingHint: ["One or both of the scans in this comparison no longer exist.", "Одна или обе записи для сравнения удалены."],
    pageMissingHint: ["That address doesn't match any view in Adler.", "В Adler нет страницы с таким адресом."],
    home: ["Back to search", "Вернуться к поиску"],
    searchHistory: ["Search by username or scan id", "Поиск по имени или ID проверки"],
    historyError: ["History unavailable. This list may be outdated.", "История недоступна. Список может быть устаревшим."],
    noCache: ["No cached entries", "Нет сохранённых записей"],
    noScans: ["No scans yet", "Пока нет проверок"],
    noScansHint: ["Run a scan to see it here", "Результат проверки появится здесь"],
    noMatches: ["Nothing matches", "Нет совпадений по запросу"],
    open: ["Open", "Открыть"],
    cancel: ["Cancel", "Отмена"],
    pick: ["Pick", "Выбрать"],
    compare: ["Compare", "Сравнить"],
    compareCancelled: ["Compare cancelled", "Сравнение отменено"],
    pickAnother: ["Pick another scan to compare", "Выберите вторую запись для сравнения"],
    comparePrevious: ["Compare with another scan", "Сравнить с другой проверкой"],
    pickPrevious: ["Choose a completed scan for", "Выберите завершённую проверку для"],
    newest: ["Most recent", "Последняя"],
    noOther: ["No other completed scans yet.", "Других завершённых проверок нет."],
    diff: ["Diff", "Сравнение"],
    back: ["Back", "Назад"],
    noDiff: ["No scan differences", "Различий нет"],
    previously: ["Previously found", "Ранее найдено"],
    still: ["still found", "по-прежнему найдено"],
    new: ["NEW", "НОВЫЕ"],
    removed: ["NOT FOUND", "НЕ НАЙДЕНО"],
    verdictChanged: ["VERDICT CHANGED", "РЕЗУЛЬТАТ ИЗМЕНИЛСЯ"],
    evidenceChanged: ["EVIDENCE CHANGED", "ДАННЫЕ ИЗМЕНИЛИСЬ"],
    verdict: ["verdict", "результат"],
    evidence: ["Evidence", "Данные"],
    profile: ["Profile", "Профиль"],
    loadingScan: ["Loading scan…", "Загрузка проверки…"],
    idle: ["Idle", "Ожидание"],
    scanning: ["Scanning", "Проверяем"],
    cancelled: ["Cancelled", "Отменено"],
    paused: ["Updates paused", "Обновления на паузе"],
    detached: ["Server work may continue until you reconnect.", "Сервер может продолжать работу во время паузы."],
    pause: ["Pause updates", "Приостановить обновления"],
    resume: ["Resume updates", "Продолжить обновления"],
    restart: ["Restart", "Начать заново"],
    rescan: ["Rescan", "Повторить"],
    done: ["Done", "Готово"],
    results: ["Results", "Результаты"],
    saved: ["Saved", "Сохранено"],
    failure: ["Save failed · Export a copy", "Не удалось сохранить · Скачайте копию"],
    ephemeral: ["Session only", "Только в этом сеансе"],
    unknownStorage: ["Save status unknown", "Статус сохранения неизвестен"],
    revision: ["Revision", "Версия записи"],
    undated: ["Date unknown", "Дата неизвестна"],
    definiteSites: ["Definite sites / source rows", "Однозначные решения по сайтам / исходные строки"],
    mismatch: ["Stored totals differed from rows", "Итоги пересчитаны по строкам"],
    of: ["of", "из"],
    found: ["found", "найдено"],
    uncertain: ["uncertain", "неясно"],
    negative: ["not found", "не найдено"],
    omitted: ["not checked", "без проверки"],
    status: ["Status", "Статус"],
    name: ["Name", "Имя"],
    time: ["Time", "Время"],
    group: ["Group", "Группы"],
    flat: ["Flat", "Список"],
    sortBy: ["Sort by", "Сортировка"],
    groupBy: ["Group by", "Группировка"],
    search: ["Search results", "Поиск по результатам"],
    export: ["Export", "Экспорт"],
    urls: ["Copy URLs", "Копировать ссылки"],
    download: ["Download", "Скачать"],
    exportScope: ["JSON and CSV include all rows, even hidden ones. Copy includes all found URLs.", "JSON и CSV включают все строки, даже скрытые. Копируются все найденные ссылки."],
    case: ["Case file", "Отчёт"],
    reports: ["Investigation report exports", "Выгрузка отчёта"],
    redacted: ["Summary only · omit identifiers", "Только сводка без идентификаторов"],
    noChecked: ["No sites scanned.", "Нет проверенных сайтов."],
    noAccounts: ["No accounts found for", "Ничего не найдено для"],
    checked: ["checked", "проверено"],
    waiting: ["Waiting for first result…", "Ожидаем первый результат…"],
    incomplete: ["Scan cancelled. Results are incomplete.", "Проверка отменена. Результаты неполные."],
    showHidden: ["not_found hidden — show", "отрицательных результатов скрыто · показать"],
    hide: ["Hide", "Скрыть"],
    selectionHidden: ["The selected row is hidden by the filter.", "Выбранная строка скрыта фильтром."],
    details: ["Details for", "Подробности для"],
    filterAdded: ["Filter added", "Фильтр добавлен"],
    copyError: ["Copy failed (clipboard blocked)", "Копирование заблокировано"],
    copyFailed: ["Copy failed", "Не удалось скопировать"],
    emptyCopy: ["No found URLs to copy", "Нет ссылок для копирования"],
    urlsCopied: ["URLs copied", "Ссылки скопированы"],
    reset: ["Reset", "Сбросить"],
    apply: ["Apply (re-scan)", "Применить и перезапустить"],
    active: ["Active", "Выбрано"],
    tags: ["Tags", "Теги"],
    searchTags: ["Search tags", "Поиск тегов"],
    popular: ["Top N most popular", "Первые N по популярности"],
    noLimit: ["Leave empty to disable", "Оставьте пустым для снятия ограничения"],
    adult: ["Adult content", "Контент для взрослых"],
    include: ["Include sites tagged", "Включить сайты с тегом"],
    interrupted: ["Stream interrupted. Resume updates to reconnect or reload this page.", "Связь прервалась. Возобновите обновления или перезагрузите страницу."],
    serverContinues: ["Updates paused. Work continues on the server.", "Обновления на паузе. Сервер продолжает работу."],
    scanFailed: ["Scan failed", "Ошибка проверки"],
    loadFailed: ["Failed to load scan", "Не удалось загрузить проверку"],
    diffFailed: ["Diff failed", "Не удалось сравнить проверки"],
    filterFailed: ["Refilter failed", "Не удалось изменить фильтры"],
    carried: ["Results carried over", "Перенесено результатов"],
    conflict: ["This scan changed. Reload before retrying.", "Запись изменилась. Обновите страницу и попробуйте снова."],
    leave: ["Leave this batch? Queued items will be dropped. The current scan may continue on the server.", "Выйти из списка? Очередь будет очищена. Сервер может продолжить текущую проверку."],
    saveFailed: ["Save failed", "Не удалось сохранить"],
    queued: ["Queued", "В очереди"],
    batchError: ["Batch finished. The last item did not start.", "Очередь завершена. Последняя проверка не запустилась."],
    catalogError: ["Failed to load catalogue", "Не удалось загрузить каталог"],
    retry: ["Retry", "Повторить"],
    retrySite: ["Retry this site", "Повторить проверку сайта"],
    expand: ["Expand for details", "Показать подробности"],
    collapse: ["Collapse", "Свернуть"],
    confidence: ["Confidence", "Оценка"],
    heuristic: ["Heuristic score", "Эвристическая оценка"],
    noDetails: ["No additional details.", "Нет дополнительных сведений."],
    reason: ["Reason", "Причина"],
    unknownReason: ["Reason unknown", "Причина неизвестна"],
    copy: ["Copy", "Копировать"],
    copied: ["Copied", "Скопировано"],
    points: ["pts", "бал."],
    legacy: ["legacy", "старая"],
    low: ["low", "низкая"],
    medium: ["medium", "средняя"],
    high: ["high", "высокая"],
    fresh: ["Original observation", "Исходное наблюдение"],
    reused: ["Reused observation", "Повторное использование"],
    unknownOrigin: ["Origin unknown", "Источник неизвестен"],
    model: ["Model", "Модель"],
    legacyModel: ["Legacy model", "Старая модель"],
    sourceModel: ["Source model", "Исходная модель"],
    unsupportedSourceModel: ["Unsupported source model", "Неподдерживаемая исходная модель"],
    legacyScore: ["Legacy score", "Прежняя оценка"],
    unknownVerification: ["Verification unknown", "Нет данных о подтверждении"],
    now: ["just now", "только что"],
    focusSearch: ["Focus search", "Перейти к поиску"],
    startScan: ["Start scan", "Запустить проверку"],
    escape: ["Pause updates / close dialog", "Приостановить обновления / закрыть окно"],
    move: ["Move selection", "Выбрать строку"],
    openURL: ["Open selected URL", "Открыть выбранную ссылку"],
    copyURL: ["Copy URL", "Копировать ссылку"],
    toggleHistory: ["Toggle history", "Открыть историю"],
    openFilters: ["Open filters", "Открыть фильтры"],
    toggleNegative: ["Show / hide NotFound", "Показать или скрыть отрицательные результаты"],
    thisDialog: ["This dialog", "Это окно"],
} as const satisfies Record<string, readonly [string, string]>;

export function t(key: keyof typeof messages): string {
    return messages[key]?.[locale() === "ru" ? 1 : 0] ?? String(key);
}

const counts = { en: new Intl.NumberFormat("en"), ru: new Intl.NumberFormat("ru") };
const categories = {
    Quick: "Быстро", Social: "Соцсети", Dev: "Разработка", Developer: "Разработка",
    Forums: "Форумы", Gaming: "Игры", Media: "Медиа", Other: "Другое", All: "Все", Custom: "Вручную",
};
export function category(label: string) {
    return locale() === "ru" ? (categories[label as keyof typeof categories] ?? label) : label;
}

export function count(n: number) { return counts[locale()].format(n); }
const plurals = new Intl.PluralRules("ru");
export function siteWord(n: number) {
    if (locale() === "en") return n === 1 ? "site" : "sites";
    switch (plurals.select(n)) {
        case "one": return "сайт";
        case "few": return "сайта";
        default: return "сайтов";
    }
}
export function sites(n: number) { return `${count(n)} ${siteWord(n)}`; }
