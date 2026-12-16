/* NewsDigest production — статус выпуска за сегодня.
   Расчёт выполняется в браузере по московскому времени (UTC+3), поэтому
   статическая сборка не зависит от текущей даты и остаётся детерминированной.
   Модуль не использует библиотеки и не обращается к сети.

   Отдельно задаются:
   - окончание редакционного окна (по умолчанию 06:50 МСК);
   - ожидаемое время готовности выпуска (по умолчанию 09:00 МСК).
   Задержкой считается отсутствие выпуска за сегодня после времени готовности,
   а не сразу после окончания редакционного окна. */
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

  function formatTime(minutes) {
    return pad2(Math.floor(minutes / 60)) + ":" + pad2(minutes % 60);
  }

  function parseTime(value, fallbackMinutes) {
    var parts = String(value || "").split(":");
    if (parts.length !== 2) return fallbackMinutes;
    var hours = Number(parts[0]);
    var minutes = Number(parts[1]);
    if (!isFinite(hours) || !isFinite(minutes) || hours < 0 || hours > 23 || minutes < 0 || minutes > 59) {
      return fallbackMinutes;
    }
    return hours * 60 + minutes;
  }

  function moscowNow(date) {
    var shifted = new Date(date.getTime() + MOSCOW_OFFSET_MS);
    return {
      date: isoDate(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate()),
      minutes: shifted.getUTCHours() * 60 + shifted.getUTCMinutes()
    };
  }

  function evaluate(latestDate, now, windowEndMinutes, releaseReadyMinutes) {
    if (!latestDate) {
      return {
        code: "none",
        label: "Выпусков нет",
        note: "Производственные выпуски ещё не опубликованы."
      };
    }
    if (!DATE_RE.test(latestDate)) {
      return { code: "unknown", label: "Статус не определён", note: "Некорректная дата последнего выпуска." };
    }
    var current = moscowNow(now);
    var yesterday = shiftIsoDate(current.date, -1);
    var latestDisplay = displayDate(latestDate);
    var windowEnd = formatTime(windowEndMinutes);
    var ready = formatTime(releaseReadyMinutes);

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
          + latestDisplay + "."
      };
    }
    if (latestDate === yesterday && current.minutes < releaseReadyMinutes) {
      return {
        code: "waiting",
        label: "Ожидается",
        note: "Редакционное окно заканчивается в " + windowEnd
          + " МСК. Ожидаемое время готовности выпуска — " + ready
          + " МСК; до него предыдущий выпуск не считается задержкой. Последний доступный выпуск — "
          + latestDisplay + "."
      };
    }
    return {
      code: "delayed",
      label: "Задержка",
      note: "После " + ready + " МСК выпуск за сегодня не опубликован. Редакционное окно закончилось в "
        + windowEnd + " МСК. Последний доступный выпуск — " + latestDisplay + "."
    };
  }

  function init() {
    var block = document.querySelector("[data-freshness]");
    if (!block) return;
    var latestDate = block.getAttribute("data-latest-date") || "";
    var windowEndMinutes = parseTime(block.getAttribute("data-window-end"), 6 * 60 + 50);
    var releaseReadyMinutes = parseTime(block.getAttribute("data-release-ready"), 9 * 60);

    var result = evaluate(latestDate, new Date(), windowEndMinutes, releaseReadyMinutes);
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
