# DESIGN_SYSTEM_BIMPROMPT.md
Дизайн-система и спецификация рескина ПО **BIMPRO МПТ** (*Модульное проектирование территории*) на основе официального брендбука **BIMPRO** для проекта `SiteEval_MVP` (Vanilla HTML5 / CSS3 / JS, без фреймворков и сборщиков).

---

## 1. Структура ассетов

Распакуйте содержимое папки `dashboard_studio/` из архива поверх существующей `SiteEval_MVP/dashboard_studio/`:

```text
SiteEval_MVP/
├── DESIGN_SYSTEM_BIMPROMPT.md          # Эта спецификация
├── ui_reference_step2.jpg              # Визуальный референс компоновки (Шаг 2)
└── dashboard_studio/
    ├── assets/
    │   ├── logo_BIMPRO.svg             # Оригинальный логотип для светлой темы
    │   ├── logo_BIMPRO_white.svg       # Оригинальный логотип для тёмной темы
    │   ├── favicon_BIMPRO.svg          # Графический знак (фавикон)
    │   ├── pattern_iso_dark.svg        # Изометрический паттерн (тёмная тема / оверлеи)
    │   ├── pattern_flat_gray.svg       # Плоскостной серый паттерн (светлая тема / оверлеи)
    │   └── icons_bimpro.svg            # Референс фирменной двухцветной иконографии
    └── fonts/
        ├── BebasNeue-Bold.ttf          # Фирменный шрифт заголовков (уже в папке)
        ├── Onest-Regular.ttf / .woff2  # Скачать с fonts.google.com/specimen/Onest
        ├── Onest-Medium.ttf / .woff2
        └── Onest-SemiBold.ttf / .woff2
```

---

## 2. Брендинг и логотип направления «МПТ» (Раздел 7 брендбука)

**Критическое правило брендбука:** запрещено изменять начертание слова `bimpro` или дописывать к нему другие буквы в строку. `МПТ` оформляется как **направление компании**:
* Оригинальный `logo_BIMPRO.svg` (`logo_BIMPRO_white.svg` в тёмной теме) остаётся нетронутым.
* Название направления **`МПТ`** размещается **над** логотипом `bimpro` с выравниванием по **правому краю** (по внешней границе буквы `o`).
* **Пропорция:** высота графического оранжевого знака = `2.2x`, высота прописных букв `МПТ` = `x` (~45% высоты знака).
* **Шрифт направления:** `Bebas Neue Bold`, цвет `#E64317`.
* **Дескриптор:** `МОДУЛЬНОЕ ПРОЕКТИРОВАНИЕ ТЕРРИТОРИИ` — используется в полной версии (печатные отчёты `report.py`, модальные заставки); в компактной шапке `studio-header` используется упрощённая версия без дескриптора либо мелкий дескриптор `7.5px` под логотипом.

### HTML-разметка для `studio-header` (`index.html`)

```html
<a href="#" class="bp-brand" aria-label="BIMPRO МПТ — Модульное проектирование территории">
  <div class="bp-brand__lockup">
    <span class="bp-brand__direction">МПТ</span>
    <img src="./assets/logo_BIMPRO.svg" alt="bimpro" class="bp-brand__logo bp-brand__logo--light" />
    <img src="./assets/logo_BIMPRO_white.svg" alt="bimpro" class="bp-brand__logo bp-brand__logo--dark" />
  </div>
  <span class="bp-brand__tagline">МОДУЛЬНОЕ ПРОЕКТИРОВАНИЕ ТЕРРИТОРИИ</span>
</a>
```

### CSS для логотипа (`style.css`)

```css
.bp-brand {
  display: inline-flex;
  flex-direction: column;
  text-decoration: none;
  user-select: none;
  flex-shrink: 0;
}

.bp-brand__lockup {
  position: relative;
  display: inline-flex;
  align-items: flex-end;
  padding-top: 10px;
}

.bp-brand__logo {
  display: block;
  height: 24px;
  width: auto;
}

.bp-brand__logo--dark { display: none; }
[data-theme="dark"] .bp-brand__logo--light { display: none; }
[data-theme="dark"] .bp-brand__logo--dark { display: block; }

.bp-brand__direction {
  position: absolute;
  top: 0;
  right: 0;
  font-family: var(--font-header);
  font-weight: 700;
  font-size: 13.5px;
  line-height: 0.9;
  letter-spacing: 0.04em;
  color: var(--bp-orange);
  text-transform: uppercase;
}

.bp-brand__tagline {
  margin-top: 3px;
  font-family: var(--font-body);
  font-weight: 500;
  font-size: 7.5px;
  line-height: 1;
  letter-spacing: 0.045em;
  color: var(--bp-text-muted);
  text-transform: uppercase;
}
```

---

## 3. Типографика и подключение шрифтов (`style.css`)

```css
@font-face {
  font-family: 'Bebas Neue';
  src: url('./fonts/BebasNeue-Bold.ttf') format('truetype');
  font-weight: 700;
  font-style: normal;
  font-display: swap;
}

@font-face {
  font-family: 'Onest';
  src: url('./fonts/Onest-Regular.woff2') format('woff2'),
       url('./fonts/Onest-Regular.ttf') format('truetype');
  font-weight: 400;
  font-style: normal;
  font-display: swap;
}

@font-face {
  font-family: 'Onest';
  src: url('./fonts/Onest-Medium.woff2') format('woff2'),
       url('./fonts/Onest-Medium.ttf') format('truetype');
  font-weight: 500;
  font-style: normal;
  font-display: swap;
}

@font-face {
  font-family: 'Onest';
  src: url('./fonts/Onest-SemiBold.woff2') format('woff2'),
       url('./fonts/Onest-SemiBold.ttf') format('truetype');
  font-weight: 600;
  font-style: normal;
  font-display: swap;
}
```

### Иерархия шрифтов по брендбуку:
* **Заголовки панелей, номера шагов, KPI-цифры, главные CTA-кнопки:** `Bebas Neue`, `font-weight: 700`, `line-height: 0.95`, `letter-spacing: 0.04em`, `text-transform: uppercase`.
* **Подзаголовки и лейблы:** `Onest`, `font-weight: 500`, `line-height: 1.2`.
* **Основной текст, таблицы, поля ввода:** `Onest` (фолбэк `Arial, sans-serif`), `font-weight: 400`, `line-height: 1.35`.
* **Кадастровые номера, координаты WGS-84, числовые таблицы ТЭП:** моноширинный стек + `font-variant-numeric: tabular-nums`.

---

## 4. Цветовые токены (Светлая и Тёмная темы)

Переключение темы выполняется через атрибут `data-theme="light"` / `data-theme="dark"` на `<html>` с сохранением выбора в `localStorage.getItem('bimprompt-theme')` и синхронизацией с `<iframe>` (`viewer_3d.html`) через `postMessage`.

```css
:root,
[data-theme="light"] {
  /* Фирменная палитра BIMPRO */
  --bp-orange: #E64317;
  --bp-orange-hover: #C83610;
  --bp-orange-dark: #931913;
  --bp-orange-tint: #FFD9CF;
  --bp-orange-soft: rgba(230, 67, 23, 0.10);

  /* Поверхности (Светлая тема — сдержанный универсальный стиль) */
  --bp-bg-app: #FFFFFF;
  --bp-bg-panel: #F8F8F8;
  --bp-bg-card: #FFFFFF;
  --bp-bg-subtle: #F1F1F1;
  --bp-bg-canvas: #EDEDED;

  /* Текст */
  --bp-text-primary: #1B1B1B;
  --bp-text-secondary: #525252;
  --bp-text-muted: #7A7A7A;

  /* Границы */
  --bp-border: #CFCECE;
  --bp-border-subtle: #E5E5E5;

  /* Статусы нормативных проверок (СП 42, СанПиН, инсоляция) */
  --bp-ok: #16A34A;
  --bp-ok-bg: rgba(22, 163, 74, 0.10);
  --bp-warn: #D97706;
  --bp-warn-bg: rgba(217, 119, 6, 0.12);
  --bp-err: #DC2626;
  --bp-err-bg: rgba(220, 38, 38, 0.10);

  /* Типографика и геометрия */
  --font-header: 'Bebas Neue', 'Onest', Arial, sans-serif;
  --font-body: 'Onest', Arial, -apple-system, sans-serif;
  --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;

  --bp-radius-sm: 4px;
  --bp-radius-md: 6px;
  --bp-radius-lg: 8px;
  --bp-shadow-float: 0 4px 16px rgba(27, 27, 27, 0.10);
}

[data-theme="dark"] {
  /* Фирменная палитра BIMPRO (Тёмная тема — технологический чёрный #1B1B1B) */
  --bp-orange: #E64317;
  --bp-orange-hover: #F05429;
  --bp-orange-dark: #FFD9CF;
  --bp-orange-tint: rgba(230, 67, 23, 0.22);
  --bp-orange-soft: rgba(230, 67, 23, 0.16);

  /* Поверхности */
  --bp-bg-app: #141414;
  --bp-bg-panel: #1B1B1B;
  --bp-bg-card: #222222;
  --bp-bg-subtle: #2A2A2A;
  --bp-bg-canvas: #121212;

  /* Текст */
  --bp-text-primary: #FFFFFF;
  --bp-text-secondary: #CFCECE;
  --bp-text-muted: #8E8E93;

  /* Границы */
  --bp-border: #333333;
  --bp-border-subtle: #292929;

  /* Статусы */
  --bp-ok: #22C55E;
  --bp-ok-bg: rgba(34, 197, 94, 0.15);
  --bp-warn: #F59E0B;
  --bp-warn-bg: rgba(245, 158, 11, 0.15);
  --bp-err: #EF4444;
  --bp-err-bg: rgba(239, 68, 68, 0.15);

  --bp-shadow-float: 0 8px 24px rgba(0, 0, 0, 0.45);
}
```

---

## 5. Правила стилизации экранов и модулей

### 5.1. Шапка (`studio-header`, `index.html`)
* Высота `56px`, фон `var(--bp-bg-app)`, нижняя граница `1px solid var(--bp-border)`.
* **Слева:** блок `.bp-brand` (логотип `bimpro` + направление `МПТ` сверху справа) + бейдж текущего ЗУ в моноширинном шрифте.
* **По центру:** 3-шаговый горизонтальный степпер (`1. Участок` → `2. УДС и кварталы` → `3. Застройка и ТЭП`). Активный шаг выделяется оранжевым кружком `#E64317`, текстом `var(--bp-text-primary)` и оранжевым нижним подчёркиванием `2px solid var(--bp-orange)`. Пройденные шаги — с галочкой `var(--bp-ok)`.
* **Справа:** переключатель темы (Светлая / Тёмная — иконка солнца/луны) + кнопка **Секции** (открывает `#modal-sections-table`, без emoji — использовать тонкую 1.5px SVG-иконку здания).

### 5.2. Боковые панели (360px слева / 340px справа)
* Фон `var(--bp-bg-panel)`, чёткие вертикальные разделители `1px solid var(--bp-border)`.
* Заголовки разделов (`ШАГ 2 — УДС И КВАРТАЛЫ`, `АНАЛИТИКА И ТЭП`) — `Bebas Neue`, `20px`, `var(--bp-text-primary)`.
* Слайдеры (`input[type="range"]`): трек `4px` `var(--bp-border)`, активная часть и бегунок (`14px`) — `var(--bp-orange)`.
* Главная кнопка действия (`РАССЧИТАТЬ ЗАСТРОЙКУ`, `ЗАФИКСИРОВАТЬ УЧАСТОК И ПЕРЕЙТИ К УДС`): фон `var(--bp-orange)`, текст `#FFFFFF`, шрифт `Bebas Neue` `16px`, `letter-spacing: 0.06em`, `height: 42px`, `border-radius: 6px`.
* Убрать все Unicode/Emoji из кнопок и заголовков — заменить на минималистичные одно- или двухцветные (`#1B1B1B` / `#E64317` в светлой, `#FFFFFF` / `#E64317` в тёмной) линейные SVG-иконки `stroke-width="1.5"` в стиле `assets/icons_bimpro.svg`.

### 5.3. Оверлей загрузки (`#canvas-loading-overlay`)
* В светлой теме использовать фоновую текстуру `assets/pattern_flat_gray.svg` (`opacity: 0.14`), в тёмной теме — `assets/pattern_iso_dark.svg` (`opacity: 0.18`).
* Прогресс-бар — оранжевый `#E64317` с чётким процентом шрифтом `Bebas Neue`.

### 5.4. 3D-сцена (`viewer_3d.html`)
* Получать тему от родительского окна через `window.addEventListener('message', ...)` (сообщение `{ type: 'SET_THEME', theme: 'light' | 'dark' }`) и применять `document.documentElement.setAttribute('data-theme', theme)`.
* Перекрасить плавающую легенду `#v3d-floating-legend`, тултипы и переключатель 3 вариантов застройки на те же CSS-переменные (`--bp-bg-card`, `--bp-border`, `--bp-orange`, `--bp-text-primary`).

### 5.5. Печатный отчёт (`src/export/report.py`)
* Использовать полную версию логотипа (`bimpro` + `МПТ` сверху справа + `МОДУЛЬНОЕ ПРОЕКТИРОВАНИЕ ТЕРРИТОРИИ` снизу).
* Придерживаться светлого стиля с акцентами `#E64317`, чёрными заголовками `#1B1B1B` (`Bebas Neue`) и наборным текстом `Onest` / `Arial`, поля и таблицы строго под `@media print` A4.

---

## 6. Готовый промпт для агента в Antigravity

Скопируйте и отправьте агенту в Antigravity после распаковки архива в корень `SiteEval_MVP/`:

> Проведи полный рескин интерфейса проекта `SiteEval_MVP` строго по спецификации в файле `DESIGN_SYSTEM_BIMPROMPT.md` и визуальному референсу `ui_reference_step2.jpg`.
>
> Что нужно сделать:
> 1. Подключи шрифты из `dashboard_studio/fonts/` (`Bebas Neue Bold` и `Onest` с фолбэком `Arial`) через `@font-face` в `dashboard_studio/style.css`.
> 2. Внедри систему цветовых токенов BIMPRO для двух тем (`data-theme="light"` и `data-theme="dark"`) с сохранением выбора в `localStorage` и кнопкой переключения темы в `studio-header`.
> 3. Замени старый логотип `SiteEval MVP` в `dashboard_studio/index.html` на фирменный блок направления **BIMPRO МПТ** по Разделу 2 из `DESIGN_SYSTEM_BIMPROMPT.md` (оригинальный `logo_BIMPRO.svg` / `logo_BIMPRO_white.svg` + `МПТ` сверху по правому краю шрифтом `Bebas Neue` цвета `#E64317`). Подключи `favicon_BIMPRO.svg`.
> 4. Переоформи шапку, 3-шаговый степпер, левую и правую панели, слайдеры, таблицы, модальные окна (`#modal-sections-table`, `#modal-bim-viewer`, `#svg-building-popover`) и оверлей расчёта (`#canvas-loading-overlay` с фирменными паттернами `pattern_flat_gray.svg` / `pattern_iso_dark.svg`). Замени все Emoji в UI на аккуратные линейные SVG-иконки.
> 5. Синхронизируй переключение темы (`light` / `dark`) между `index.html` и `iframe` `viewer_3d.html` через `postMessage`, обнови стили плавающей легенды и переключателя 3 вариантов в `viewer_3d.html`.
> 6. Обнови шапку и палитру печатного HTML/PDF-отчёта в `src/export/report.py` в стиле BIMPRO МПТ.
>
> **Важно:** не ломай существующую JS-логику (`app.js`), API-эндпоинты (`/api/progress` и др.), 2D SVG-отрисовку, MapLibre GL JS и интеграцию с `bim-viewer` (WASM). После правок проверь отображение всех 3 шагов в светлой и тёмной темах.
