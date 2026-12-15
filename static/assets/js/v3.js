/* NewsDigest v3 — статус выпуска за сегодня.
   Расчёт выполняется в браузере по московскому времени (UTC+3), поэтому
   статическая сборка не зависит от текущей даты и остаётся детерминированной.
   Модуль не использует библиотеки и не обращается к сети. */
(function (root) {
  "use strict";

  var MOSCOW_OFFSET_MS = 3 * 60 * 60 * 1000;
  var DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

  function pad2(number) {
    return number < 10 ? "0" + number : String(number);
  }

  function isoDate(year, month, day) {
    return year + "-" + pad2(month) + "-" + pad2(day);
  }

  function shiftIsoDate(value, days) {
    var parts = value.split("-");
    var date = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]) + days));
    return isoDate(date.getUTCFullYear(), date.getUTCMonth() + 1, date.getUTCDate());
  }

  function displayDate(value) {
    var parts = value.split("-");
    return parts[2] + "." + parts[1] + "." + parts[0];
  }

  function formatDeadline(minutes) {
    return pad2(Math.floor(minutes / 60)) + ":" + pad2(minutes % 60);
  }

  function moscowNow(date) {
    var shifted = new Date(date.getTime() + MOSCOW_OFFSET_MS);
    return {
      date: isoDate(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate()),
      minutes: shifted.getUTCHours() * 60 + shifted.getUTCMinutes()
    };
  }

  function evaluate(latestDate, now, deadlineMinutes) {
    if (!DATE_RE.test(latestDate)) {
      return { code: "unknown", label: "Статус не определён", note: "Некорректная дата последнего выпуска." };
    }
    var current = moscowNow(now);
    var yesterday = shiftIsoDate(current.date, -1);
    var latestDisplay = displayDate(latestDate);
    var deadline = formatDeadline(deadlineMinutes);

    if (latestDate === current.date) {
      return {
        code: "today",
        label: "Опубликован",
        note: "Выпуск за сегодня опубликован. Последний доступный выпуск — " + latestDisplay + "."
      };
    }
    if (latestDate > current.date) {
      return {
        code: "future",
        label: "Дата выпуска в будущем",
        note: "Последний доступный выпуск датирован будущим числом относительно текущей даты МСК — "
          + latestDisplay + ". Для синтетического демонстрационного набора это ожидаемо."
      };
    }
    if (latestDate === yesterday && current.minutes < deadlineMinutes) {
      return {
        code: "waiting",
        label: "Ожидается",
        note: "Выпуск за сегодня ещё не опубликован. До " + deadline
          + " МСК это не считается задержкой; последний доступный выпуск — " + latestDisplay + "."
      };
    }
    return {
      code: "delayed",
      label: "Задержка",
      note: "После " + deadline + " МСК выпуск за сегодня отсутствует. Последний доступный выпуск — "
        + latestDisplay + "."
    };
  }

  function init() {
    var block = document.querySelector("[data-freshness]");
    if (!block) return;
    var latestDate = block.getAttribute("data-latest-date") || "";
    var deadlineParts = (block.getAttribute("data-deadline") || "06:50").split(":");
    var deadlineMinutes = Number(deadlineParts[0]) * 60 + Number(deadlineParts[1]);
    if (!isFinite(deadlineMinutes)) deadlineMinutes = 6 * 60 + 50;

    var result = evaluate(latestDate, new Date(), deadlineMinutes);
    var state = block.querySelector("[data-freshness-state]");
    var note = block.querySelector("[data-freshness-note]");
    if (state) {
      state.textContent = result.label;
      state.classList.remove("pill--ready", "pill--unknown", "pill--delay");
      state.classList.add(
        result.code === "today" ? "pill--ready" : result.code === "delayed" ? "pill--delay" : "pill--unknown"
      );
    }
    if (note) note.textContent = result.note;
    block.setAttribute("data-freshness-code", result.code);
  }

  root.NewsDigestFreshness = { evaluate: evaluate };

  if (typeof document === "undefined") return;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(typeof window !== "undefined" ? window : globalThis);
