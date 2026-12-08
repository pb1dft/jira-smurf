// The Gantt chart page of jira-smurf. jira_smurf.py puts this script in the page after DATA, the
// object with the stories, plans and settings of the chart; see gantt_page_data there.
gantt.plugins({ marker: true });
var WORKDAYS = new Set(DATA.workdays);  // the days of the week that are workdays, as numbers of Date.getDay()
var typeIconImages = DATA.iconImages;  // {icon address: data URI} of the issue type icons from Jira
var showChanges = false;  // true while a plan is picked in the Compare with plan list
function signed(value, unit) {
  var number = Math.round(Math.abs(value) * 10) / 10;
  return (value > 0 ? "+" : "−") + number + unit;
}
var MOVED_ROUNDING = DATA.movedRounding;  // the Moved column rounds to a multiple of this many working days
// "NEW" for a story that is not in the baseline, or the working days its end date moved.
function movedText(task) {
  if (!showChanges) return "";
  if (task.is_new) return "<span class='delta-up'>NEW</span>";
  var moved = Math.round((task.moved_days || 0) / MOVED_ROUNDING) * MOVED_ROUNDING;
  if (!moved) return "";
  var cls = moved > 0 ? "delta-up" : "delta-down";
  return "<span class='" + cls + "'>" + signed(moved, "d") + "</span>";
}
// The plans before today, newest first: {date, stories: {key: [start, end, progress, total hours,
// remaining hours, status]}}. End is the moment the work is done. A date without a time is at 00:00.
var earlierPlans = DATA.plans;
var nowMoment = parseMoment(DATA.now);  // the moment the chart was made, where open work starts
var defaultComparePlan = DATA.compareDate;  // the plan of --since, used when the address names none
var comparePlan = null;  // the plan picked in the Compare with plan list
// The working days from one moment to another, to one decimal: a part of a day counts as that part
function workingDaysBetween(from, to) {
  var sign = 1;
  if (to < from) { var t = from; from = to; to = t; sign = -1; }
  var days = 0;
  for (var d = gantt.date.day_start(new Date(from)); d < to; d = gantt.date.add(d, 1, "day")) {
    if (!WORKDAYS.has(d.getDay()) || holidays.has(dayKey(d))) continue;
    var next = gantt.date.add(d, 1, "day");
    days += (Math.min(to, next) - Math.max(from, d)) / (next - d);
  }
  return sign * Math.round(days * 10) / 10;
}
// The moment of a YYYY-MM-DD or YYYY-MM-DD HH:MM text. A date without a time is at 00:00.
function parseMoment(text) {
  return gantt.date.str_to_date("%Y-%m-%d %H:%i")(text.length > 10 ? text : text + " 00:00");
}
// The last day of a bar that ends at the moment end
function lastDayOf(end) {
  return gantt.date.day_start(new Date(end.getTime() - 60 * 1000));
}
function formatHours(hours) {
  return Math.round(hours * 10) / 10 + "h";
}
// The latest plan on or before a date, or the oldest plan when there is none
function planOnOrBefore(day) {
  var plans = earlierPlans.filter(function(plan) { return plan.date <= day; });
  return plans.length ? plans[0] : earlierPlans[earlierPlans.length - 1];
}
// Mark each task with its changes since the compared plan, as the Moved column, the striped lines,
// the info popup and the summary use them, and fill in the stories that are no longer in the plan.
function applyComparison() {
  var plan = comparePlan;
  showChanges = !!plan;
  var parse = parseMoment;
  // The moment of the chart, so the page says the same whenever it is opened
  var today = dayKey(nowMoment);
  var fields = ["is_new", "base_start", "base_end", "base_open", "base_total", "hours_delta", "moved_days", "late",
                "in_compare"];
  var summary = { newStories: [], newHours: 0, grew: [], grewHours: 0, shrank: [], shrankHours: 0,
                   late: [], lateHours: 0, removed: [], removedHours: 0, end: null, remaining: 0 };
  var removedGroup = null;
  gantt.eachTask(function(task) {
    fields.forEach(function(field) { delete task[field]; });
    if (task.removed && !task.parent) removedGroup = task;
    if (!plan || task.removed || task.is_epic || task.is_space || !task.story_key) return;
    // A story still in the plan
    summary.remaining += task.hours || 0;
    if (!summary.end || task.end_date > summary.end) summary.end = task.end_date;
    var base = plan.stories[task.story_key];
    if (!base) {
      task.is_new = true;
      summary.newStories.push(task);
      summary.newHours += task.hours || 0;
      return;
    }
    task.base_start = base[0];
    task.base_end = base[1];
    task.base_open = base[2] < 1;
    // For a done story, the bar shows the days it was worked on, so this is how much earlier or later
    // it finished than that plan said
    task.moved_days = workingDaysBetween(parse(base[1]), task.end_date);
    if (task.progress >= 1) return;
    if (base[3] !== null && base[3] !== undefined) {
      var delta = (task.total_hours || 0) - base[3];
      if (Math.abs(delta) >= 0.5) {
        task.base_total = base[3];
        task.hours_delta = delta;
        if (delta > 0) { summary.grew.push(task); summary.grewHours += delta; }
        else { summary.shrank.push(task); summary.shrankHours += delta; }
      }
    }
    if (base[2] < 1 && base[1] <= today) {
      task.late = true;
      summary.late.push(task);
      summary.lateHours += task.hours || 0;
    }
  });
  // The open stories of the compared plan that are no longer in the plan, with their dates in that plan
  if (removedGroup) {
    var first = null, last = null;
    gantt.eachTask(function(task) {
      var base = plan && plan.stories[task.story_key];
      if (!base || base[2] >= 1) return;
      task.in_compare = true;
      task.start_date = parse(base[0]);
      task.end_date = parse(base[1]);
      task.status = base[5];
      // The assignee in that plan; older plans have none, and then the story is not filtered
      task.assignee = base[6] === undefined ? null : base[6];
      task.effort = formatHours(base[4]);
      summary.removed.push(task);
      summary.removedHours += base[4];
      if (!first || task.start_date < first) first = task.start_date;
      if (!last || task.end_date > last) last = task.end_date;
    }, removedGroup.id);
    if (first) {
      removedGroup.in_compare = true;
      removedGroup.start_date = first;
      removedGroup.end_date = last;
      removedGroup.effort = formatHours(summary.removedHours);
    }
  }
  gantt.config.columns = gantt.config.columns.filter(function(column) { return column !== movedColumn; });
  if (plan) gantt.config.columns.push(movedColumn);
  showChangesSummary(plan, summary);
}
// The dates of each epic and space in the compared plan, from the same stories as its bar: those that the
// filters show. With done stories hidden, the line of an epic so starts where its first open story was
// planned, not where its done stories were. Call it after the filters set the dates of the bars.
function compareGroups() {
  if (!comparePlan) return;
  var parse = parseMoment;
  function span(task, children, isShown) {
    delete task.base_start;
    delete task.base_end;
    delete task.moved_days;
    var end = null;
    children.forEach(function(child) {
      // An epic without stories is not planned and is not in a stored plan, so it counts in neither end
      if (!isShown(child) || child.roadmap) return;
      if (!end || child.end_date > end) end = child.end_date;
      if (!child.base_start) return;
      if (!task.base_start || child.base_start < task.base_start) task.base_start = child.base_start;
      if (!task.base_end || child.base_end > task.base_end) task.base_end = child.base_end;
    });
    if (task.base_end && end) task.moved_days = workingDaysBetween(parse(task.base_end), end);
  }
  function children(task) {
    return gantt.getChildren(task.id).map(function(id) { return gantt.getTask(id); });
  }
  // The stories without an epic are a group, not one piece of work, so it gets no bar and no changes
  gantt.eachTask(function(task) {
    if (task.is_epic && !task.roadmap && !task.no_bar) span(task, children(task), isStoryShown);
  });
  gantt.eachTask(function(task) {
    if (task.is_space) span(task, children(task), isTaskShownByFilters);
  });
}
// The box under the chart that explains how the plan changed since the compared plan
function showChangesSummary(plan, s) {
  var box = document.getElementById("changes-summary");
  box.hidden = !plan;
  if (!plan) { box.innerHTML = ""; return; }
  var parse = parseMoment;
  function escape(text) {
    return String(text).replace(/[&<>"']/g, function(c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  }
  function storyList(stories) {
    if (!stories.length) return "";
    return "<details><summary>Show stories</summary><ul>" + stories.map(function(task) {
      // The text of a task is "KEY: title"
      return "<li><a href='" + escape(DATA.jiraUrl) + "/browse/" + encodeURIComponent(task.story_key) + "' target='_blank'>" +
        escape(task.story_key) + "</a>" + escape(task.text.slice(task.story_key.length)) + "</li>";
    }).join("") + "</ul></details>";
  }
  function hours(value) {
    return value ? signed(value, "h") : "0h";
  }
  function row(label, stories, value) {
    var noun = stories.length === 1 ? "story" : "stories";
    return "<li><b>" + stories.length + " " + label.replace("{noun}", noun) + "</b>: " + hours(value) +
      storyList(stories) + "</li>";
  }
  var baseEnd = null, baseRemaining = 0;
  Object.keys(plan.stories).forEach(function(key) {
    var base = plan.stories[key];
    if (!baseEnd || base[1] > baseEnd) baseEnd = base[1];
    baseRemaining += base[4];
  });
  var lastDay = gantt.date.date_to_str("%Y-%m-%d");
  var endLine = "";
  if (baseEnd && s.end) {
    var moved = workingDaysBetween(parse(baseEnd), s.end);
    endLine = "<p>The plan end moved from <b>" + lastDay(lastDayOf(parse(baseEnd))) + "</b> to <b>" +
      lastDay(lastDayOf(s.end)) + "</b> (" + (moved ? signed(moved, " working days") : "no change") +
      ").</p>";
  }
  box.innerHTML = "<h3>Changes since the plan of " + escapeText(plan.date) + "</h3>" + endLine +
    "<p>Remaining work went from " + formatHours(baseRemaining) + " to " + formatHours(s.remaining) + ".</p><ul>" +
    row("new {noun}", s.newStories, s.newHours) +
    row("{noun} with a larger estimate", s.grew, s.grewHours) +
    row("{noun} with a smaller estimate", s.shrank, s.shrankHours) +
    row("{noun} no longer in the plan", s.removed, -s.removedHours) +
    "<li><b>" + s.late.length + " " + (s.late.length === 1 ? "story" : "stories") +
    " planned to be done by now but still open</b>: " + formatHours(s.lateHours) + " remaining" +
    storyList(s.late) + "</li></ul>";
}
// The list of earlier plans. The plan comes from ?compare= in the address, else from --since.
function initComparePlan() {
  if (!earlierPlans.length) return;
  var select = document.getElementById("compare-plan");
  earlierPlans.forEach(function(plan) {
    var option = document.createElement("option");
    option.value = plan.date;
    option.textContent = plan.date;
    select.appendChild(option);
  });
  document.getElementById("compare-plan-wrap").hidden = false;
  var asked = new URLSearchParams(location.search).get("compare");
  if (asked === "none") comparePlan = null;
  else if (asked && /^\d{4}-\d{2}-\d{2}$/.test(asked)) comparePlan = planOnOrBefore(asked);
  else if (defaultComparePlan) comparePlan = planOnOrBefore(defaultComparePlan);
  select.value = comparePlan ? comparePlan.date : "";
  select.classList.toggle("comparing", !!comparePlan);
  applyComparison();
}
function onComparePlanChange() {
  var select = document.getElementById("compare-plan");
  comparePlan = earlierPlans.find(function(plan) { return plan.date === select.value; }) || null;
  select.classList.toggle("comparing", !!comparePlan);
  // Keep the choice in the address, so a reload or a shared link shows the same comparison
  try {
    var url = new URL(location.href);
    url.searchParams.set("compare", select.value || "none");
    history.replaceState(null, "", url);
  } catch (e) {}
  applyComparison();
  applyFilters();
}
gantt.config.date_format = "%Y-%m-%d %H:%i";
// Bars start and end at any minute, so dhtmlx must not round them to whole days
gantt.config.duration_unit = "minute";
gantt.config.readonly = true;
gantt.config.grid_resize = true;
// The titles of all columns, and the columns after the Story column in their order, from [columns]
var columnTitles = DATA.columnTitles;
var columnOrder = DATA.columnOrder;
var shortDate = gantt.date.date_to_str("%d %M");
var columnDefs = {
  status: {name: "status", align: "left", width: 120,
    template: function(task) { return escapeText(task.status || ""); } },
  points: {name: "points", align: "center", width: 70,
    template: function(task) {
      if (!task.points) return "";
      // Orange like the impl badge when the story is longer in implementation than its estimate
      var over = task.implementation_days != null && task.implementation_days > task.estimate_days;
      return "<span class='points-badge" + (over ? " points-over" : "") + "'>" + task.points + "</span>";
    } },
  hours: {name: "hours_estimate", align: "center", width: 70,
    template: function(task) { return task.hours_estimate || ""; } },
  sprint: {name: "sprint", align: "center", width: 70,
    template: function(task) {
      return task.sprint ? "<span title='" + escapeText(task.sprint_name) + "'>" + escapeText(task.sprint) + "</span>" : "";
    } },
  assignee: {name: "assignee", align: "left", width: 120,
    template: function(task) { return task.story_key && task.assignee ? escapeText(task.assignee) : ""; } },
  due: {name: "due_date", align: "center", width: 80,
    template: function(task) {
      return task.due_date ? shortDate(gantt.date.str_to_date("%Y-%m-%d")(task.due_date)) : "";
    } },
  start: {name: "start", align: "center", width: 80,
    template: function(task) { return task.start_date && !task.no_bar ? shortDate(task.start_date) : ""; } },
  end: {name: "end", align: "center", width: 80,
    template: function(task) { return task.end_date && !task.no_bar ? shortDate(lastDayOf(task.end_date)) : ""; } },
  remaining: {name: "remaining", align: "center", width: 80,
    template: function(task) { return task.effort || ""; } }
};
gantt.config.columns = [
  {name: "text", width: 400, tree: true, resize: true,
    label: columnTitles.story + " <span class='tree-buttons'>" +
      "<button onclick='setAllOpen(false); event.stopPropagation();'>Collapse all</button>" +
      "<button onclick='setAllOpen(true); event.stopPropagation();'>Expand all</button></span>",
    template: function(task) {
      var image = typeIconImages[task.icon_url];
      var icon = image ? "<img class='type-icon" + (task.is_space ? " space-avatar" : "") + "' src='" + escapeText(image) + "' alt=''>" :
        task.icon ? "<span class='type-icon'>" + task.icon + "</span>" : "";
      // The badges come before the name, so a long name does not hide them
      return icon + (task.badges_html || "") +
        "<span>" + escapeText(task.text) + "</span>";
    } }
].concat(columnOrder.map(function(key) {
  return Object.assign({label: columnTitles[key], resize: true}, columnDefs[key]);
}));
// Shown while a plan is compared
var movedColumn = {name: "moved", label: columnTitles.moved, align: "center", width: 70, resize: true,
                   template: movedText};
gantt.templates.tooltip_text = function(start, end, task) {
  if (!task.text) return "";
  var fmt = gantt.date.date_to_str("%d %M %Y");
  var text = "<b>" + escapeText(task.text) + "</b><br/>" + fmt(start) + " – " + fmt(lastDayOf(end));
  // The reasons name team members from Jira, so they are text, not HTML
  if (task.critical) task.critical_reasons.forEach(function(reason) { text += "<br/>Critical path: " + escapeText(reason); });
  if (task.roadmap) text += "<br/>No stories yet. The bar shows the start and due date of the epic in Jira.";
  if (task.unestimated) {
    text += task.type === "project" || gantt.hasChild(task.id)
      ? "<br/>Some stories have no estimate in Jira, so the default hours are used for them"
      : "<br/>No estimate in Jira, so the default hours are used";
  }
  if (task.time_spent) {
    text += "<br/>Time spent in Jira: " + formatHours(task.time_spent) + " of " + formatHours(task.total_hours) +
      ", so " + Math.round(task.progress * 100) + "% done";
  }
  if (task.jira_start_date) {
    text += "<br/>Start date in Jira: " + fmt(gantt.date.str_to_date("%Y-%m-%d")(task.jira_start_date));
  }
  if (task.due_date) {
    var due = gantt.date.str_to_date("%Y-%m-%d")(task.due_date);
    text += "<br/>Due: " + fmt(due) + (end > gantt.date.add(due, 1, "day") ? " (planned to end later)" : "");
  }
  if (!showChanges) return text;
  var since = comparePlan.date;
  if (task.is_new) text += "<br/>New since the plan of " + since;
  if (task.removed && task.parent) text += "<br/>In the plan of " + since + ", no longer in the plan";
  if (task.base_start) {
    var parse = parseMoment;
    var baseEnd = lastDayOf(parse(task.base_end));
    text += "<br/>Plan of " + since + ": " + fmt(parse(task.base_start)) + " – " + fmt(baseEnd);
    if (task.moved_days) {
      text += " (<span class='" + (task.moved_days > 0 ? "delta-up" : "delta-down") + "'>" +
        signed(task.moved_days, " working days") + "</span>)";
    }
    // A story done since that plan: when it finished against that plan, and how long it took against its
    // estimate. Not against the days of that plan, which only has the remaining work of a story in progress.
    if (task.progress >= 1 && task.base_open) {
      var took = workingDaysBetween(task.start_date, task.end_date);
      var days = function(n) { return n === 1 ? "1 working day" : n + " working days"; };
      text += "<br/>Done " + (task.moved_days < 0 ? days(-task.moved_days) + " earlier than planned"
                              : task.moved_days > 0 ? days(task.moved_days) + " later than planned" : "on the planned day") +
        ". It took " + days(took) + "; its estimate is " + days(task.estimate_days) +
        (task.points ? " (" + task.points + " SP)" : "") + ".";
    }
  }
  if (task.hours_delta) text += "<br/>Estimate: " + task.base_total + "h → " + (task.base_total + task.hours_delta) + "h";
  if (task.late) text += "<br/>Planned to be done by now";
  return text;
};
gantt.config.open_tree_initial_level = 1;
gantt.config.row_height = 32;
gantt.config.bar_height = 24;
gantt.config.fit_tasks = true;
gantt.config.show_progress = true;
// Holidays and days off in the date row of the header. At the day and week levels a day shows a flag on a
// holiday, and the initials of each team member who is off that day. A long absence is one bar across its days.
// At the month, quarter, half year and year levels a week, month or quarter shows a flag when it has a holiday and the initials of the
// team members who are off in it. Only the team members that the Team member filter shows are marked.
var holidayDays = new Set(DATA.holidays);
var daysOff = DATA.daysOff;
var BUDGET = DATA.budget;  // {member: hours a year}, from max_hours_per_year
var WORKLOAD = DATA.workload;  // {member: [[start, end, kind, hours, days]]}, the pieces of the workload bars
var DAYS_OFF_BAR_FROM = DATA.daysOffBarFrom;  // the working days off that make a bar in the date header
var HOLIDAY_ICON = DATA.holidayIcon;  // the mark of a holiday in the date header, or "none"
var offByDay = {};  // {"YYYY-MM-DD": [{member, run}]} for the days off of short absences
var barLanes = 0;
daysOff.forEach(function(member) {
  member.runs.forEach(function(run) {
    if (run.lane !== null) { barLanes = Math.max(barLanes, run.lane + 1); return; }
    run.days.forEach(function(day) { (offByDay[day] = offByDay[day] || []).push({ member: member, run: run }); });
  });
});
var TOP_ROW = 24, BAR_LANE = 11;
// Without holiday flags and days off there is nothing to mark, so the date row has only the date
var MARK_ROW = HOLIDAY_ICON !== "none" || daysOff.length > 0;
var DAY_ROW = MARK_ROW ? 34 + barLanes * BAR_LANE : 26;  // date, marks and the bars of long absences
var SUMMARY_ROW = MARK_ROW ? 34 : 26;
var MAX_AVATARS = 3;
var isoDay = gantt.date.date_to_str("%Y-%m-%d");
var shortDay = gantt.date.date_to_str("%d %M");
var parseDay = gantt.date.str_to_date("%Y-%m-%d");
var HOLIDAY_MARKS = {
  flag: "<svg class='holiday-flag' viewBox='0 0 12 14' width='11' height='13' aria-hidden='true'>" +
    "<path d='M1.5 1v12' stroke='currentColor' stroke-width='1.5' stroke-linecap='round'/>" +
    "<path d='M2.5 1.5h8l-2 3 2 3h-8z' fill='currentColor'/></svg>",
  star: "<svg class='holiday-flag' viewBox='0 0 14 14' width='12' height='12' aria-hidden='true'>" +
    "<path d='M7 1l1.8 3.9 4.2.5-3.1 2.9.8 4.2L7 10.4l-3.7 2.1.8-4.2L1 5.4l4.2-.5z' fill='currentColor'/></svg>",
  calendar: "<svg class='holiday-flag' viewBox='0 0 12 13' width='11' height='12' aria-hidden='true'>" +
    "<rect x='0.75' y='1.75' width='10.5' height='10.5' rx='1.5' fill='#fff' stroke='currentColor' stroke-width='1.5'/>" +
    "<rect x='0.75' y='1.75' width='10.5' height='3' fill='currentColor'/>" +
    "<rect x='4.5' y='7' width='3' height='3' fill='currentColor'/></svg>",
  dot: "<svg class='holiday-flag' viewBox='0 0 10 10' width='8' height='8' aria-hidden='true'>" +
    "<circle cx='5' cy='5' r='4' fill='currentColor'/></svg>",
  text: "<span class='holiday-flag holiday-text'>HOL</span>"
};
var HOLIDAY_MARK = HOLIDAY_MARKS[HOLIDAY_ICON] || "";
function escapeText(text) {
  return String(text).replace(/[&<>"']/g, function(c) {
    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
  });
}
function isMemberMarked(member) {
  return Object.keys(selectedMembers).length === 0 || !!selectedMembers[member.name];
}
function isWeekend(date) {
  return !WORKDAYS.has(date.getDay());
}
function avatarHtml(member) {
  return "<span class='off-avatar' style='background:" + member.color + "'>" + escapeText(member.initials) + "</span>";
}
// The avatars of the members, at most MAX_AVATARS and then "+N"
function avatarStack(members) {
  var shown = members.length > MAX_AVATARS + 1 ? members.slice(0, MAX_AVATARS) : members;
  var html = shown.map(avatarHtml).join("");
  if (shown.length < members.length) html += "<span class='off-avatar off-more'>+" + (members.length - shown.length) + "</span>";
  return html;
}
// The cell of the date row: the date, a line with the marks and, under it, the bars. tip is the text of the popup.
function markedCell(label, marks, tip, bars) {
  if (!MARK_ROW) return label;
  return "<div class='marked-cell'><div class='marked-label'>" + label + "</div>" +
    "<div class='marked-marks'" + (tip ? " data-mark-tip='" + escapeText(tip) + "'" : "") + ">" + marks + "</div>" +
    (bars || "") + "</div>";
}
function runText(member, run) {
  var n = run.days.length;
  return member.name + ": off " + (run.first === run.last ? shortDay(parseDay(run.first)) :
    shortDay(parseDay(run.first)) + " to " + shortDay(parseDay(run.last))) + " (" + n + " working day" + (n === 1 ? "" : "s") + ")";
}
// The bars of the long absences that go over this day. The initials are on the first day and on each Monday.
function dayBars(date, key) {
  var html = "";
  daysOff.forEach(function(member) {
    if (!isMemberMarked(member)) return;
    member.runs.forEach(function(run) {
      if (run.lane === null || key < run.first || key > run.last) return;
      var cls = "off-bar" + (key === run.first ? " bar-first" : "") + (key === run.last ? " bar-last" : "");
      var label = key === run.first || date.getDay() === 1 ? escapeText(member.initials) : "";
      html += "<div class='" + cls + "' style='background:" + member.color + ";bottom:" + (2 + run.lane * BAR_LANE) + "px'" +
        " data-mark-tip='" + escapeText(runText(member, run)) + "'>" + label + "</div>";
    });
  });
  return html;
}
// A weekend or a holiday in the date row is grey, as in the timeline under it
function holidayCellClass(date) {
  return isWeekend(date) || holidayDays.has(isoDay(date)) ? "weekend" : "";
}
function dayCell(format) {
  var label = gantt.date.date_to_str(format);
  return function(date) {
    var key = isoDay(date);
    var marks = "", tip = "";
    if (holidayDays.has(key) && !isWeekend(date)) {
      if (HOLIDAY_ICON !== "none") {
        marks = HOLIDAY_MARK;
        tip = "Holiday";
      }
    } else {
      var members = (offByDay[key] || []).filter(function(off) { return isMemberMarked(off.member); });
      marks = avatarStack(members.map(function(off) { return off.member; }));
      tip = members.map(function(off) { return runText(off.member, off.run); }).join("\n");
    }
    return markedCell(label(date), marks, tip, dayBars(date, key));
  };
}
// The cell of a week or month: a flag with the number of holidays, and the members with days off in it
function summaryCell(format, unit) {
  // format is a date format such as "%M", or a function that gives the label of a date
  var label = typeof format === "function" ? format : gantt.date.date_to_str(format);
  return function(date) {
    var end = gantt.date.add(date, 1, unit);
    var holidays = [], offDays = {};
    for (var d = new Date(date); d < end; d = gantt.date.add(d, 1, "day")) {
      var key = isoDay(d);
      if (holidayDays.has(key) && !isWeekend(d)) holidays.push(shortDay(d));
    }
    // Per member the number of days off in this week or month, and the periods they are in, cut to it
    var from = isoDay(date), to = isoDay(gantt.date.add(end, -1, "day"));
    var offPeriods = {};
    daysOff.forEach(function(member) {
      if (!isMemberMarked(member)) return;
      member.runs.forEach(function(run) {
        var days = run.days.filter(function(day) { return day >= from && day <= to; });
        if (!days.length) return;
        offDays[member.name] = (offDays[member.name] || 0) + days.length;
        var first = shortDay(parseDay(days[0])), last = shortDay(parseDay(days[days.length - 1]));
        (offPeriods[member.name] = offPeriods[member.name] || []).push(first === last ? first : first + " to " + last);
      });
    });
    var members = daysOff.filter(function(member) { return offDays[member.name]; });
    var marks = "", tips = [];
    if (holidays.length && HOLIDAY_ICON !== "none") {
      marks += HOLIDAY_MARK + (holidays.length > 1 ? "<span class='holiday-count'>" + holidays.length + "</span>" : "");
      tips.push((holidays.length > 1 ? "Holidays: " : "Holiday: ") + holidays.join(", "));
    }
    marks += avatarStack(members);
    members.forEach(function(member) {
      var n = offDays[member.name];
      tips.push(member.name + ": " + n + " day" + (n === 1 ? "" : "s") + " off (" + offPeriods[member.name].join(", ") + ")");
    });
    return markedCell(label(date), marks, tips.join("\n"));
  };
}
// A half year as a unit of the timeline, so its columns start on 1 January and 1 July
gantt.date.halfyear_start = function(date) {
  return new Date(date.getFullYear(), date.getMonth() < 6 ? 0 : 6, 1);
};
gantt.date.add_halfyear = function(date, inc) {
  return gantt.date.add(date, inc * 6, "month");
};
function halfYearLabel(date) {
  return (date.getMonth() < 6 ? "H1 " : "H2 ") + date.getFullYear();
}
function quarterLabel(date) {
  return "Q" + (Math.floor(date.getMonth() / 3) + 1);
}
gantt.ext.zoom.init({
  levels: [
    {
      name: "day",
      scale_height: DAY_ROW,
      min_column_width: 80,
      scales: [{ unit: "day", step: 1, format: dayCell("%d %M"), sticky: false, css: holidayCellClass }]
    },
    {
      name: "week",
      scale_height: TOP_ROW + DAY_ROW,
      min_column_width: 50,
      scales: [
        { unit: "week", step: 1, format: "Week %W" },
        { unit: "day", step: 1, format: dayCell("%j %D"), sticky: false, css: holidayCellClass }
      ]
    },
    {
      name: "month",
      scale_height: TOP_ROW + SUMMARY_ROW,
      min_column_width: 120,
      scales: [
        { unit: "month", step: 1, format: "%F %Y" },
        { unit: "week", step: 1, format: summaryCell("W%W", "week"), sticky: false }
      ]
    },
    {
      name: "quarter",
      scale_height: TOP_ROW + SUMMARY_ROW,
      min_column_width: 90,
      scales: [
        { unit: "year", step: 1, format: "%Y" },
        { unit: "month", step: 1, format: summaryCell("%M", "month"), sticky: false }
      ]
    },
    {
      name: "half year",
      scale_height: TOP_ROW + SUMMARY_ROW,
      min_column_width: 45,
      scales: [
        { unit: "halfyear", step: 1, format: halfYearLabel },
        { unit: "month", step: 1, format: summaryCell("%M", "month"), sticky: false }
      ]
    },
    {
      name: "year",
      scale_height: TOP_ROW + SUMMARY_ROW,
      min_column_width: 60,
      scales: [
        { unit: "year", step: 1, format: "%Y" },
        { unit: "quarter", step: 1, format: summaryCell(quarterLabel, "quarter"), sticky: false }
      ]
    }
  ]
});
gantt.ext.zoom.setLevel("week"); // initial level before fit
// Open or close every epic, so the chart shows all stories or only the epics.
// The spaces stay open, so their epics stay in sight.
function setAllOpen(open) {
  gantt.batchUpdate(function() {
    gantt.eachTask(function(task) {
      if (!gantt.hasChild(task.id)) return;
      if (open || task.is_space) gantt.open(task.id);
      else gantt.close(task.id);
    });
  });
}
function setZoom(level) {
  gantt.ext.zoom.setLevel(level);
  makeLabelRoom(false);
  // Fit All picks a level itself, but its own button is the one to mark
  var active = chosenZoom || "fit all";
  document.querySelectorAll("#toolbar button").forEach(function(b) {
    b.classList.toggle("active", b.textContent.toLowerCase() === active);
  });
}
var LABEL_ROOM = 300;  // pixels after the last bar, for the text next to it such as the assignee and the end date
// Sets the end of the timeline LABEL_ROOM pixels after the last shown bar, at the current scale. With onlyGrow,
// the end does not move earlier. Returns true when the end moved.
function makeLabelRoom(onlyGrow) {
  var project = shownDates();
  if (!project.end_date) return false;
  var start = gantt.config.start_date;
  var barsMs = gantt.date.add(project.end_date, 1, "day") - start;
  var scale = gantt.getScale();
  var columnMs = gantt.date.add(start, scale.step || 1, scale.unit) - start;
  var pixelsPerMs = gantt.config.min_column_width / columnMs;
  var area = gantt.$task.offsetWidth;
  var totalMs = barsMs + LABEL_ROOM / pixelsPerMs;
  // A timeline narrower than the chart gets wider columns, so keep LABEL_ROOM pixels of the chart width free
  if (totalMs * pixelsPerMs < area && area > LABEL_ROOM) totalMs = barsMs * area / (area - LABEL_ROOM);
  var end = new Date(start.getTime() + totalMs);
  if (onlyGrow && end <= gantt.config.end_date) return false;
  if (Math.abs(end - gantt.config.end_date) < 3600 * 1000) return false;
  gantt.config.end_date = end;
  gantt.render();
  // dhtmlx rounds the timeline out to whole columns, which can make stretched columns narrower than computed
  var barsEnd = new Date(start.getTime() + barsMs);
  for (var i = 0; i < 2; i++) {
    var missing = LABEL_ROOM - (gantt.getScale().full_width - gantt.posFromDate(barsEnd));
    if (missing < 1) break;
    var msPerPixel = (gantt.config.end_date - start) / gantt.posFromDate(gantt.config.end_date);
    gantt.config.end_date = new Date(gantt.config.end_date.getTime() + missing * msPerPixel);
    gantt.render();
  }
  return true;
}
var chosenZoom = null;  // the level picked with a zoom button, or null to fit the chart to the shown stories
function chooseZoom(level) {
  chosenZoom = level;
  if (level) setZoom(level);
  else zoomToFit();
  if (PERIODS[level]) showPeriod(level);
}
// The Year and Half year buttons show the next 12 or 6 months from the moment the chart was made: the
// columns, quarters or months, share the width of the timeline, and the view starts at that moment.
// Fit All keeps their narrow columns, to fit a long plan.
var PERIODS = { "year": { months: 12, columns: 4 }, "half year": { months: 6, columns: 6 } };
function showPeriod(level, start) {
  gantt.config.min_column_width = Math.floor(gantt.$task.offsetWidth / PERIODS[level].columns);
  var first = new Date(start || nowMoment);
  if (first < gantt.config.start_date) gantt.config.start_date = gantt.date.day_start(new Date(first));
  makeLabelRoom(false);
  // The timeline reaches the end of the 12 or 6 months, also when the plan ends sooner, so the view can start now
  var end = gantt.date.add(new Date(first), PERIODS[level].months, "month");
  if (gantt.config.end_date < end) gantt.config.end_date = end;
  gantt.render();
  gantt.scrollTo(gantt.posFromDate(first), null);
}
// At the Year and Half year levels, the 12 or 6 months from the left edge of the view, as [start, end),
// so from the moment the chart was made until the view scrolls; null at other levels
function periodInView() {
  var period = PERIODS[chosenZoom];
  if (!period) return null;
  // Printing scrolls the timeline to its start, but the page shows the period of the screen
  var start = gantt.dateFromPos(printState ? printState.x : gantt.getScrollState().x);
  if (!start) return null;
  // The view starts at the moment the chart was made; a pixel more or less of scrolling does not move that
  if (Math.abs(start - nowMoment) < 864e5) start = new Date(nowMoment);
  return [start, gantt.date.add(new Date(start), period.months, "month")];
}
var hideDone = false;
var selectedMembers = {};  // {assignee: true} for the team members whose stories are shown; empty shows all
var memberCounts = {};  // {assignee: count element} in the badges
var epicDates = {};  // {epicId: {start_date, end_date}} with the dates from all stories
var epicTotals = {};  // {epicId: {effort, points}} with the totals of all stories
function isFiltering() {
  return hideDone || Object.keys(selectedMembers).length > 0;
}
function isStoryShown(task) {
  if (hideDone && task.progress >= 1) return false;
  return Object.keys(selectedMembers).length === 0 || !!selectedMembers[task.assignee];
}
function isTaskShown(task) {
  if (task.removed) {
    if (!showChanges || !task.in_compare) return false;
    if (!isFiltering()) return true;
    // The group of stories no longer in the plan is shown while one of them is
    if (!task.parent) return gantt.getChildren(task.id).some(function(id) { return isTaskShown(gantt.getTask(id)); });
    return task.assignee === null || task.assignee === undefined || isStoryShown(task);
  }
  // A search shows its matches and their epics, also when a filter hides them
  if (searchVisibleIds[task.id]) return true;
  return isTaskShownByFilters(task);
}
// Whether the filters show a story or epic that is still in the plan, apart from a search.
function isTaskShownByFilters(task) {
  if (!isFiltering()) return true;
  // An epic without stories has no team member
  if (task.roadmap) return Object.keys(selectedMembers).length === 0;
  // A space is shown while one of its epics is
  if (task.is_space) return gantt.getChildren(task.id).some(function(id) {
    return isTaskShownByFilters(gantt.getTask(id));
  });
  if (gantt.hasChild(task.id)) return !!shownStoryDates(task.id);
  return isStoryShown(task);
}
// Earliest start and latest end of the stories of an epic that pass the filters, or null.
function shownStoryDates(epicId) {
  var start = null, end = null;
  gantt.eachTask(function(child) {
    if (child.is_epic || !isStoryShown(child)) return;
    if (!start || child.start_date < start) start = child.start_date;
    if (!end || child.end_date > end) end = child.end_date;
  }, epicId);
  return start ? { start_date: start, end_date: end } : null;
}
// Earliest start and latest end of the epics of a space that pass the filters, or null.
function shownEpicDates(spaceId) {
  var start = null, end = null;
  gantt.getChildren(spaceId).forEach(function(id) {
    var epic = gantt.getTask(id);
    if (!isTaskShownByFilters(epic)) return;
    if (!start || epic.start_date < start) start = epic.start_date;
    if (!end || epic.end_date > end) end = epic.end_date;
  });
  return start ? { start_date: start, end_date: end } : null;
}
gantt.attachEvent("onBeforeTaskDisplay", function(id, task) {
  return isTaskShown(task);
});
// A click on an epic in the Story column opens or closes it, instead of selecting it and scrolling to its bar.
// The arrow in front of the epic does this already, so a click on the arrow is left to dhtmlx.
gantt.attachEvent("onTaskClick", function(id, e) {
  var target = e && e.target;
  if (!target || !target.closest(".gantt_grid_data") || target.closest(".gantt_tree_icon")) return true;
  if (!gantt.hasChild(id)) return true;
  if (gantt.getTask(id).$open) gantt.close(id);
  else gantt.open(id);
  return false;
});
// Remaining hours and points of the stories of an epic or space that pass the filters.
// The hours get a "?" when one of those stories has no estimate.
function shownStoryTotals(epicId) {
  var hours = 0, points = 0, estimate = 0, guess = false;
  gantt.eachTask(function(child) {
    if (child.is_epic || !isStoryShown(child)) return;
    hours += child.hours || 0;
    points += child.points_value || 0;
    estimate += child.hours_estimate_value || 0;
    if (child.unestimated) guess = true;
  }, epicId);
  return {
    effort: Math.round(hours * 10) / 10 + "h" + (guess ? "?" : ""),
    points: points ? String(Math.round(points * 100) / 100) : "",
    hours_estimate: estimate ? formatHours(estimate) : "",
  };
}
// Show in each badge the number of stories of that member that pass the done filter.
function updateMemberCounts() {
  var counts = {};
  gantt.eachTask(function(task) {
    if (!task.assignee || (hideDone && task.progress >= 1)) return;
    // A story no longer in the plan counts only while the compared plan shows it
    if (task.removed && !(showChanges && task.in_compare)) return;
    counts[task.assignee] = (counts[task.assignee] || 0) + 1;
  });
  Object.keys(memberCounts).forEach(function(name) {
    memberCounts[name].textContent = counts[name] || 0;
  });
}
// One badge per assignee of the stories, "Unassigned" last. A click selects or deselects that member.
function buildMemberFilter() {
  var counts = {};
  gantt.eachTask(function(task) {
    if (task.assignee) counts[task.assignee] = (counts[task.assignee] || 0) + 1;
  });
  var names = Object.keys(counts).sort(function(a, b) {
    if (a === "Unassigned" || b === "Unassigned") return a === "Unassigned" ? 1 : -1;
    return a.localeCompare(b);
  });
  var bar = document.getElementById("member-filter");
  var label = document.createElement("span");
  label.className = "filter-label";
  label.textContent = "Team member:";
  bar.appendChild(label);
  names.forEach(function(name) {
    var badge = document.createElement("button");
    badge.className = "member-badge";
    badge.textContent = name;
    var count = document.createElement("span");
    count.className = "count";
    memberCounts[name] = count;
    badge.appendChild(count);
    badge.onclick = function() {
      if (selectedMembers[name]) delete selectedMembers[name]; else selectedMembers[name] = true;
      badge.classList.toggle("active", !!selectedMembers[name]);
      applyFilters();
    };
    bar.appendChild(badge);
  });
  var clear = document.createElement("button");
  clear.id = "member-clear";
  clear.textContent = "Show all";
  clear.onclick = function() {
    selectedMembers = {};
    bar.querySelectorAll(".member-badge").forEach(function(b) { b.classList.remove("active"); });
    applyFilters();
  };
  bar.appendChild(clear);
}
var showCritical = false;
function toggleCritical() {
  showCritical = document.getElementById("show-critical").checked;
  gantt.render();
}
function applyFilters() {
  hideDone = !document.getElementById("show-done").checked;
  var budgetBlock = document.getElementById("budget");
  if (budgetBlock) {
    var shownCards = 0;
    budgetBlock.querySelectorAll(".budget-card").forEach(function(card) {
      card.hidden = hideDone && card.dataset.active !== "1";
      if (!card.hidden) shownCards++;
    });
    budgetBlock.hidden = shownCards === 0;
  }
  document.getElementById("member-clear").style.display = Object.keys(selectedMembers).length ? "" : "none";
  // The epics first, as a space takes its dates from them
  gantt.eachTask(function(task) {
    if (!task.is_epic || task.removed || task.roadmap) return;
    if (!epicDates[task.id]) epicDates[task.id] = { start_date: task.start_date, end_date: task.end_date };
    var dates = isFiltering() ? shownStoryDates(task.id) : null;
    // A "project" task takes its dates from all its children, so use a plain task while stories are hidden.
    task.type = dates ? "task" : "project";
    task.start_date = (dates || epicDates[task.id]).start_date;
    task.end_date = (dates || epicDates[task.id]).end_date;
    // The totals of the epic row count only the stories that are shown
    if (!epicTotals[task.id]) epicTotals[task.id] = { effort: task.effort, points: task.points,
                                                     hours_estimate: task.hours_estimate };
    var totals = isFiltering() ? shownStoryTotals(task.id) : epicTotals[task.id];
    task.effort = totals.effort;
    task.points = totals.points;
    task.hours_estimate = totals.hours_estimate;
  });
  gantt.eachTask(function(task) {
    if (!task.is_space) return;
    if (!epicDates[task.id]) epicDates[task.id] = { start_date: task.start_date, end_date: task.end_date };
    var dates = isFiltering() ? shownEpicDates(task.id) : null;
    task.type = dates ? "task" : "project";
    task.start_date = (dates || epicDates[task.id]).start_date;
    task.end_date = (dates || epicDates[task.id]).end_date;
    if (!epicTotals[task.id]) epicTotals[task.id] = { effort: task.effort, points: task.points,
                                                     hours_estimate: task.hours_estimate };
    var totals = isFiltering() ? shownStoryTotals(task.id) : epicTotals[task.id];
    task.effort = totals.effort;
    task.points = totals.points;
    task.hours_estimate = totals.hours_estimate;
  });
  compareGroups();
  updateMemberCounts();
  showShownDates();
}
// Keep the timeline at the chosen zoom level, or fit it to the shown stories when no level is chosen
function showShownDates() {
  if (!chosenZoom) {
    zoomToFit();
    gantt.render();
    return;
  }
  // Keep the timeline and the day at its left edge. The timeline only grows, so stories that
  // the filter shows again, such as done stories, are on it.
  var leftDate = gantt.dateFromPos(gantt.getScrollState().x);
  growTimeline();
  gantt.render();
  gantt.scrollTo(gantt.posFromDate(leftDate), null);
}
function shownDates() {
  var start = null, end = null;
  gantt.eachTask(function(task) {
    // Stories that left the plan have old dates, so they do not count for the shown range
    if (!isTaskShown(task) || task.removed) return;
    if (!start || task.start_date < start) start = task.start_date;
    if (!end || task.end_date > end) end = task.end_date;
  });
  return { start_date: start, end_date: end };
}
// Scrolls the timeline so that the current day is in the middle, and grows the timeline when it does not reach that day.
function scrollToToday() {
  var today = gantt.date.day_start(nowMoment);
  // The marker goes at a quarter of the view from the left, so most of the view shows the future
  var before = gantt.$task.offsetWidth / 4;
  var after = gantt.$task.offsetWidth - before;
  // A timeline that does not reach the marker grows past it, so the marker can scroll to that place
  if (today < gantt.config.start_date || today >= gantt.config.end_date) {
    var dayWidth = gantt.posFromDate(gantt.date.add(gantt.config.start_date, 1, "day")) -
      gantt.posFromDate(gantt.config.start_date);
    if (today < gantt.config.start_date) {
      gantt.config.start_date = gantt.date.add(today, -Math.ceil(before / dayWidth), "day");
    } else {
      gantt.config.end_date = gantt.date.add(today, Math.ceil(after / dayWidth) + 1, "day");
    }
    gantt.render();
  }
  gantt.scrollTo(Math.max(0, gantt.posFromDate(nowMoment) - before), null);
}
function zoomToFit() {
  var project = shownDates();
  if (!project.start_date || !project.end_date) return;
  workloadPaused = true;
  try {
    fitLevel(project);
  } finally {
    workloadPaused = false;
  }
  drawWorkload();
}
function fitLevel(project) {
  gantt.config.start_date = project.start_date;
  gantt.config.end_date = gantt.date.add(project.end_date, 1, "day");
  var areaWidth = gantt.$task.offsetWidth;
  // The bars must fit in the space left after the text next to them
  var barsWidth = areaWidth - LABEL_ROOM;
  var levels = ["day", "week", "month", "quarter", "half year", "year"];
  // Pick the most detailed level that fits, trying "day" first
  var best = "year";
  for (var i = 0; i < levels.length; i++) {
    gantt.ext.zoom.setLevel(levels[i]);
    var cols = gantt.getScale().count;
    var minWidth = gantt.config.min_column_width || 50;
    if (cols * minWidth <= barsWidth) {
      best = levels[i];
      break;
    }
  }
  setZoom(best);
  // A long range does not fit even at the widest level, so make its columns narrower
  for (var round = 0; round < 3; round++) {
    var count = gantt.getScale().count;
    if (count * gantt.config.min_column_width <= areaWidth) break;
    gantt.config.min_column_width = Math.max(20, Math.floor(areaWidth / count));
    gantt.render();
    makeLabelRoom(false);
  }
}
var searchTerm = "";
var searchMatchIds = {};      // {taskId: true} for tasks whose own text matches
var searchVisibleIds = {};    // {taskId: true} for matches + their ancestors (kept un-dimmed)
function endsAfterDueDate(task) {
  if (!task.due_date) return false;
  var dayAfterDue = gantt.date.add(gantt.date.str_to_date("%Y-%m-%d")(task.due_date), 1, "day");
  return task.end_date > dayAfterDue;
}
function changeBarClass(task) {
  if (!showChanges) return "";
  if (task.removed) return " change-removed";
  return task.late ? " change-late" : "";
}
function changeRowClass(task) {
  if (!showChanges) return "";
  if (task.removed && task.parent) return "change-removed-row";
  return task.is_new ? "change-new-row" : "";
}
function joinClasses() {
  return Array.prototype.filter.call(arguments, Boolean).join(" ");
}
// True when a story under the epic or space is on the critical path
function hasCriticalStory(task) {
  var found = false;
  gantt.eachTask(function(child) { if (child.is_story && child.critical) found = true; }, task.id);
  return found;
}
// True when the critical path is shown and the row is not on it: a story off the path, or an epic or
// space without a story on it
function isCriticalDim(task) {
  if (!showCritical) return false;
  if (task.is_story) return !task.critical;
  return (task.is_epic || task.is_space) && !hasCriticalStory(task);
}
gantt.templates.task_class = function(start, end, task) {
  // Red for ending after the due date wins over yellow for being behind the baseline
  var pastDueDate = !task.removed && task.progress < 1 && endsAfterDueDate(task);
  var base = (task.progress >= 1 ? "clickable-task task-done" : "clickable-task") +
    (pastDueDate ? " due-late" : changeBarClass(task)) +
    (task.roadmap ? " roadmap-epic" : "") + (task.no_bar ? " no-bar" : "") + (task.is_space ? " space-bar" : "");
  if (showCritical && task.is_story && task.critical) base += " critical";
  if (isCriticalDim(task)) base += " critical-dim";
  if (!searchTerm || searchVisibleIds[task.id]) return base;
  return base + " search-dim";
};
var statusClasses = DATA.statusClasses;  // {lowercase status: CSS class} for the row background
function statusRowClass(task) {
  return statusClasses[(task.status || "").toLowerCase()] || "";
}
function epicRowClass(task) {
  // Not task.type: the filters turn an epic into a plain task while some of its stories are hidden
  return task.is_epic ? "epic-row" : task.is_space ? "space-row" : "";
}
gantt.templates.task_row_class = function(start, end, task) {
  return joinClasses(epicRowClass(task), statusRowClass(task), changeRowClass(task),
    searchTerm && searchMatchIds[task.id] ? "search-match-row" : "");
};
gantt.templates.grid_row_class = function(start, end, task) {
  var base = joinClasses(epicRowClass(task), task.progress >= 1 ? "task-done-row" : "",
    statusRowClass(task), changeRowClass(task), task.stripe_class || "", isCriticalDim(task) ? "critical-dim-row" : "");
  if (!searchTerm) return base;
  if (searchMatchIds[task.id]) return (base + " search-match-row").trim();
  if (searchVisibleIds[task.id]) return base;
  return (base + " search-dim-row").trim();
};
function onSearchInput() {
  var raw = document.getElementById("search-input").value.trim().toLowerCase();
  searchTerm = raw;
  document.getElementById("search-input").classList.toggle("searching", !!raw);
  searchMatchIds = {};
  searchVisibleIds = {};
  var countEl = document.getElementById("search-count");
  if (!raw) {
    countEl.textContent = "";
    gantt.refreshData();
    return;
  }
  var firstMatchId = null;
  var matchCount = 0;
  var hiddenCount = 0;
  var opened = {};
  // Each gantt.open() redraws the chart, so open the epics of all matches in one batch
  gantt.batchUpdate(function() {
    gantt.eachTask(function(task) {
      if (task.$search_text === undefined) {
        task.$search_text = ((task.text || "") + " " + (task.story_key || "") + " " +
          (task.badges_text || "")).toLowerCase();
      }
      if (task.$search_text.indexOf(raw) === -1) return;
      // A story no longer in the plan stays hidden when the compared plan or a filter hides it
      if (task.removed && !isTaskShown(task)) return;
      searchMatchIds[task.id] = true;
      searchVisibleIds[task.id] = true;
      matchCount++;
      if (!task.removed && !isTaskShownByFilters(task)) hiddenCount++;
      if (firstMatchId === null) firstMatchId = task.id;
      var p = gantt.getParent(task.id);
      while (p && p !== gantt.config.root_id && !opened[p]) {
        opened[p] = true;
        searchVisibleIds[p] = true;
        gantt.open(p);
        p = gantt.getParent(p);
      }
    });
  });
  countEl.textContent = (matchCount === 1 ? "1 match" : matchCount + " matches") +
    (hiddenCount ? " (" + hiddenCount + " hidden by filters)" : "");
  gantt.refreshData();
  // A match that a filter hides can be outside the timeline, for example a done story
  if (hiddenCount && growTimeline()) gantt.render();
  if (firstMatchId !== null) gantt.showTask(firstMatchId);
}
// Make the timeline as wide as the shown stories, without making it smaller. Return true when it grew.
function growTimeline() {
  var project = shownDates();
  var grown = false;
  if (project.start_date && project.start_date < gantt.config.start_date) {
    gantt.config.start_date = project.start_date;
    grown = true;
  }
  if (project.end_date) {
    var end = gantt.date.add(project.end_date, 1, "day");
    if (end > gantt.config.end_date) {
      gantt.config.end_date = end;
      grown = true;
    }
  }
  if (grown) gantt.render();
  if (makeLabelRoom(true)) grown = true;
  return grown;
}
// Search when the typing pauses, not on every key
var searchTimer = null;
function onSearchTyping() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(onSearchInput, 150);
}
gantt.templates.task_text = function(start, end, task) {
  if (task.removed || task.roadmap) return escapeText(task.text);
  return escapeText(task.text) + " " + Math.round(task.progress * 100) + "%";
};
gantt.templates.rightside_text = function(start, end, task) {
  var parts = [];
  if (task.assignee) {
    var name = escapeText(task.assignee);
    if (task.auto_assigned) {
      name += " <span class='auto-badge' title='Not assigned in Jira: the planner picked the team member who is free first'>auto</span>";
    }
    parts.push(name);
  }
  if (task.age_days !== null && task.age_days !== undefined) {
    var created = gantt.date.date_to_str("%d %M %Y")(gantt.date.str_to_date("%Y-%m-%d")(task.created));
    var days = task.age_days === 1 ? "1 day" : task.age_days + " days";
    parts[parts.length - 1] = (parts[parts.length - 1] || "") +
      " <span class='age-badge' title='Created " + created + ", " + days + " ago'>" + task.age_days + "d</span>";
  }
  if (task.implementation_days !== null && task.implementation_days !== undefined) {
    var moved = gantt.date.date_to_str("%d %M %Y")(gantt.date.str_to_date("%Y-%m-%d")(task.implementation_date));
    var plural = function(n) { return n === 1 ? "1 working day" : n + " working days"; };
    var diff = Math.round((task.implementation_days - task.estimate_days) * 10) / 10;
    var verdict = diff > 0 ? plural(diff) + " over the estimate"
                : diff < 0 ? plural(-diff) + " left in the estimate" : "exactly the estimate";
    var title = "Started in " + task.implementation_status + " on " + moved + ". " +
      plural(task.implementation_days) + " in " + task.implementation_status + " or a later status" +
      (task.implementation_parked ? ", not counting the days back in an earlier status" : "") +
      ". Estimate: " + plural(task.estimate_days) +
      (task.points ? " (" + task.points + " SP)" : "") + ", so " + verdict + ".";
    parts[parts.length - 1] = (parts[parts.length - 1] || "") +
      " <span class='impl-badge" + (diff > 0 ? " impl-over" : "") + "' title='" + escapeText(title) + "'>impl " +
      task.implementation_days + "/" + task.estimate_days + "d</span>";
  }
  // end is the day after the last day of the bar, as in the info popup
  parts.push(gantt.date.date_to_str("%d %M")(lastDayOf(end)));
  return "<span style='font-size:11px;color:#666;'>" + parts.join(" • ") + "</span>";
};
var holidays = new Set(DATA.holidays);
var dayKey = gantt.date.date_to_str("%Y-%m-%d");
gantt.templates.timeline_cell_class = function(task, date) {
  var scale = gantt.getState().scale_unit;
  if (scale !== "day") return "";
  if (isWeekend(date) || holidays.has(dayKey(date))) return "weekend";
  return "";
};
// Thin striped lines at the dates of the compared plan, under the bars, in the dark shade of the bar color.
function drawBaselineBars() {
  var area = gantt.$task_data;
  if (!area) return;
  var layer = document.getElementById("baseline-layer");
  if (!layer || layer.parentNode !== area) {
    layer = document.createElement("div");
    layer.id = "baseline-layer";
    area.appendChild(layer);
  }
  layer.innerHTML = "";
  if (!showChanges) return;
  var parse = parseMoment;
  gantt.eachTask(function(task) {
    if (!task.base_start || task.no_bar || !gantt.isTaskVisible(task.id)) return;
    var pos = gantt.getTaskPosition(task, parse(task.base_start), parse(task.base_end));
    var bar = document.createElement("div");
    bar.className = "baseline-bar";
    // The same shade as the done part of a bar: the bar color under 30% black
    if (task.color) bar.style.backgroundColor = "color-mix(in srgb, " + task.color + " 70%, black)";
    bar.style.left = pos.left + "px";
    bar.style.width = Math.max(pos.width, 2) + "px";
    // pos.top is the top of the row and the bar is centered in it
    bar.style.top = Math.round(pos.top + (pos.rowHeight + pos.height) / 2) + 1 + "px";
    layer.appendChild(bar);
  });
}
gantt.attachEvent("onDataRender", drawBaselineBars);
// A red diamond at the end of the due day of each story with a due date in Jira.
function drawDueMarkers() {
  var area = gantt.$task_data;
  if (!area) return;
  var layer = document.getElementById("due-layer");
  if (!layer || layer.parentNode !== area) {
    layer = document.createElement("div");
    layer.id = "due-layer";
    area.appendChild(layer);
  }
  layer.innerHTML = "";
  var parse = gantt.date.str_to_date("%Y-%m-%d");
  gantt.eachTask(function(task) {
    if (!task.due_date || !gantt.isTaskVisible(task.id)) return;
    var dayAfter = gantt.date.add(parse(task.due_date), 1, "day");
    var pos = gantt.getTaskPosition(task, dayAfter, dayAfter);
    var marker = document.createElement("div");
    marker.className = "due-marker";
    marker.title = "Due " + task.due_date;
    // The marker is 12px wide with its border, so move it back by half of that
    marker.style.left = Math.round(pos.left - 6) + "px";
    marker.style.top = Math.round(pos.top + pos.rowHeight / 2 - 6) + "px";
    layer.appendChild(marker);
  });
}
gantt.attachEvent("onDataRender", drawDueMarkers);
// The bars of the workload section, on the timeline of the chart: the names column is as wide as the
// grid and the bars as wide as the timeline, which they follow when it scrolls. Only the rows of the
// selected team members are shown.
// Time off of fewer than minDays working days is left out: the pieces on both sides of it join into
// one bar, and a different kind of piece starts where the time off ended
function joinOverTimeOff(pieces, minDays) {
  var joined = [];
  pieces.forEach(function(piece) {
    if (piece[2] === "off" && piece[4] < minDays) return;
    var last = joined[joined.length - 1];
    if (last && last[2] === piece[2]) {
      last[1] = piece[1];
      last[3] += piece[3];
      return;
    }
    if (last) last[1] = piece[0];
    joined.push(piece.slice());
  });
  return joined;
}
var workloadPaused = false;  // true while Fit All tries levels, so the workload is drawn once at the end
// The pieces of each member with their start and end as times in ms, read once
var WORKLOAD_MS = {};
Object.keys(WORKLOAD).forEach(function(member) {
  WORKLOAD_MS[member] = WORKLOAD[member].map(function(piece) {
    return { start: parseMoment(piece[0]).getTime(), end: parseMoment(piece[1]).getTime(), kind: piece[2],
             hours: piece[3] };
  });
});
function drawWorkload() {
  var section = document.getElementById("workload");
  if (!section || !gantt.$task || workloadPaused) return;
  // A closed section is drawn when it opens; its header still shows the dates of the hours
  if (!section.open) {
    scrollWorkload();
    return;
  }
  var names = document.getElementById("workload-names");
  var view = document.getElementById("workload-timeline");
  var canvas = document.getElementById("workload-canvas");
  names.style.width = gantt.$grid.offsetWidth + "px";
  view.style.width = gantt.$task.offsetWidth + "px";
  canvas.innerHTML = "";
  canvas.style.width = gantt.getScale().full_width + "px";
  var rowHeight = 32;
  var barHeight = Math.min(gantt.config.bar_height, rowHeight - 4);  // as the bars of the chart
  // In a scale of days, all time off is grey, as the weekends and holidays in the chart. In the other
  // scales, only time off long enough for a bar in the date header is.
  var showTimeOff = gantt.getState().scale_unit === "day";
  var parse = parseMoment;
  var shortDay = gantt.date.date_to_str("%d %M");
  var kindNames = { work: "work", off: "time off", available: "available" };
  var row = 0;
  names.querySelectorAll(".workload-name").forEach(function(label) {
    var member = label.getAttribute("data-member");
    label.hidden = Object.keys(selectedMembers).length > 0 && !selectedMembers[member];
    if (label.hidden) return;
    var top = row++ * rowHeight;
    var line = document.createElement("div");
    line.className = "workload-row";
    line.style.top = top + "px";
    line.style.height = rowHeight + "px";
    canvas.appendChild(line);
    // Work and available time are bars, as in the chart; time off is a grey background, as the weekends
    var pieces = WORKLOAD[member] || [];
    (showTimeOff ? pieces : joinOverTimeOff(pieces, DAYS_OFF_BAR_FROM)).forEach(function(piece) {
      var start = parse(piece[0]), end = parse(piece[1]);
      var left = gantt.posFromDate(start);
      var off = piece[2] === "off";
      var bar = document.createElement("div");
      bar.className = off ? "workload-off" : "workload-piece workload-" + (piece[2] === "available" ? "free" : "work");
      bar.style.left = left + "px";
      bar.style.width = Math.max(1, gantt.posFromDate(end) - left) + "px";
      bar.style.top = (off ? top : top + (rowHeight - barHeight) / 2) + "px";
      bar.style.height = (off ? rowHeight : barHeight) + "px";
      var first = shortDay(start), last = shortDay(lastDayOf(end));
      bar.title = member + ": " + kindNames[piece[2]] + ", " + (first === last ? first : first + " \u2013 " + last) +
        ", " + Math.round(piece[3] * 10) / 10 + " h";
      canvas.appendChild(bar);
    });
  });
  canvas.style.height = row * rowHeight + "px";
  var today = document.createElement("div");
  today.className = "workload-today";
  today.style.left = gantt.posFromDate(nowMoment) + "px";
  canvas.appendChild(today);
  scrollWorkload();
}
function scrollWorkload() {
  var canvas = document.getElementById("workload-canvas");
  if (canvas) canvas.style.transform = "translateX(" + -gantt.getScrollState().x + "px)";
  // A scroll fires many events; the hours follow once per frame
  if (hoursFrame === null) {
    hoursFrame = requestAnimationFrame(function() {
      hoursFrame = null;
      updateWorkloadHours();
    });
  }
}
var hoursFrame = null;
// The available hours next to each name are those of the dates in view, so they follow the zoom level
// and the scrolling of the timeline. A piece of available time counts for the part of it in view.
function availableHours(member, from, to) {
  return pieceHours(member, "available", from, to);
}
// The months from one date to another, with a part of a month as a fraction of that month
function monthsBetween(from, to) {
  var months = 0;
  while (gantt.date.add(new Date(from), months + 1, "month") <= to) months++;
  var start = gantt.date.add(new Date(from), months, "month");
  var next = gantt.date.add(new Date(from), months + 1, "month");
  return months + (to - start) / (next - start);
}
// The hours of a member's pieces of one kind, such as "work", for the part of them in a range
function pieceHours(member, kind, from, to) {
  var total = 0, lo0 = from.getTime(), hi0 = to.getTime();
  (WORKLOAD_MS[member] || []).forEach(function(piece) {
    if (piece.kind !== kind) return;
    var lo = Math.max(piece.start, lo0), hi = Math.min(piece.end, hi0);
    if (hi > lo) total += piece.hours * (hi - lo) / (piece.end - piece.start);
  });
  return total;
}
// With max_hours_per_year, the available hours of a range are its budget, max_hours_per_year for 12
// months and that part of it for fewer, without the planned work in it. Only the part of the range from
// the moment the chart was made, and while the member is in the team, has a budget: time that is over,
// or outside the team, has none. Holidays and days off come out of the time outside the budget, so they
// do not lower it.
function budgetHours(member, from, to) {
  var budget = BUDGET[member];
  var start = new Date(Math.max(from, nowMoment));
  // The in_team periods, as [first day, day after the last day); no periods is always in the team
  var periods = (budget.in_team || [[null, null]]).map(function(period) {
    return [period[0] ? parseMoment(period[0]) : start,
            period[1] ? gantt.date.add(parseMoment(period[1]), 1, "day") : to];
  });
  var months = 0;
  periods.forEach(function(period) {
    var lo = new Date(Math.max(start, period[0])), hi = new Date(Math.min(to, period[1]));
    if (hi > lo) months += monthsBetween(lo, hi);
  });
  return budget.hours * months / 12 - pieceHours(member, "work", from, to);
}
var rangeDay = gantt.date.date_to_str("%d %M %Y");
function updateWorkloadHours() {
  var names = document.getElementById("workload-names");
  if (!names || !gantt.$task) return;
  var range = workloadRange();
  if (!range) return;  // the timeline has no scale yet
  var from = range[0], to = range[1];
  var text = range[2];
  var shown = document.getElementById("workload-range");
  if (shown && shown.textContent !== text) shown.textContent = text;
  names.querySelectorAll(".workload-name").forEach(function(label) {
    if (label.hidden) return;
    var free = label.querySelector(".workload-free-label");
    var member = label.getAttribute("data-member");
    var budget = BUDGET[member];
    var hours = Math.round(budget ? budgetHours(member, from, to) : availableHours(member, from, to)) + " h available";
    // Only a changed text is written, so scrolling does not rewrite every row
    if (free.textContent !== hours) free.textContent = hours;
    var title = budget
      ? "From " + text + ": " + budget.hours + " h a year for these months from now while in the team, " +
        "without the planned work"
      : "Available hours from " + text + ", the dates in view";
    if (free.title !== title) free.title = title;
  });
}
// The dates the workload hours are of, as [from, to, text]: the 12 or 6 months at the Year and Half year
// levels, otherwise the dates in view; while printing, those of the screen. null without a scale.
function workloadRange() {
  if (printState && printState.range) return printState.range;
  var scroll = gantt.getScrollState();
  // At the Year and Half year levels the hours are those of the next 12 or 6 months
  var period = periodInView();
  var from = period ? period[0] : gantt.dateFromPos(scroll.x);
  var to = period ? period[1] : gantt.dateFromPos(scroll.x + gantt.$task.offsetWidth);
  if (!from || !to) return null;
  // A period ends at the same time of day as it starts, so its last whole day is the day before
  var last = period ? lastDayOf(gantt.date.day_start(new Date(to))) : lastDayOf(to);
  return [from, to, rangeDay(from) + " \u2013 " + rangeDay(last)];
}
gantt.attachEvent("onGanttScroll", scrollWorkload);
// Swiping left or right over the workload bars scrolls the timeline of the chart, and so the bars
(function() {
  var view = document.getElementById("workload-timeline");
  if (!view) return;
  view.addEventListener("wheel", function(event) {
    var dx = event.deltaX || (event.shiftKey ? event.deltaY : 0);
    if (!dx) return;  // an up or down scroll scrolls the page
    event.preventDefault();
    gantt.scrollTo(gantt.getScrollState().x + dx, null);
  }, { passive: false });
  var touchX = null;
  view.addEventListener("touchstart", function(event) { touchX = event.touches[0].clientX; }, { passive: true });
  view.addEventListener("touchmove", function(event) {
    if (touchX === null) return;
    var x = event.touches[0].clientX;
    gantt.scrollTo(gantt.getScrollState().x + touchX - x, null);
    touchX = x;
  }, { passive: true });
  view.addEventListener("touchend", function() { touchX = null; });
})();
// After a resize, the Year and Half year levels again fit their months in the width, from the same start
var resizeTimer = null;
window.addEventListener("resize", function() {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(function() {
    if (printState) return;
    var period = periodInView();
    if (period) showPeriod(chosenZoom, period[0]);
    else drawWorkload();
  }, 150);
});
gantt.attachEvent("onDataRender", drawWorkload);
// The workload is drawn when its section opens, also when printing opens it
(function() {
  var section = document.getElementById("workload");
  if (section) section.addEventListener("toggle", drawWorkload);
})();
// Make the chart as tall as its shown rows, but no taller than the window.
function fitHeight() {
  if (printState) return;  // while printing, the chart is as large as all its rows
  var content = gantt.config.scale_height + gantt.getVisibleTaskCount() * gantt.config.row_height +
    (gantt.config.scroll_size || 20) + 2;
  var height = Math.max(150, Math.min(content, window.innerHeight - 110)) + "px";
  var container = document.getElementById("gantt_here");
  if (container.style.height === height) return;
  container.style.height = height;
  gantt.setSizes();
}
gantt.attachEvent("onDataRender", fitHeight);
window.addEventListener("resize", fitHeight);
// Printing, also with Export PDF, puts the whole chart on one page: all shown rows and the whole
// timeline at the current zoom level, with the sections below the chart. Afterwards the page is put back.
var printState = null;  // the page before printing: {height, title, x, y}
var PDF_MAX_SIDE = 19000;  // px; PDF readers may not open a page side above 200 inches
var printPageStyle = document.createElement("style");
document.head.appendChild(printPageStyle);
function preparePrint() {
  if (printState) return;
  var container = document.getElementById("gantt_here");
  var scroll = gantt.getScrollState();
  // The workload hours keep the dates of the screen, also when the whole timeline is printed
  var range = workloadRange();
  printState = { height: container.style.height, title: document.title, x: scroll.x, y: scroll.y, range: range };
  // The sections below the chart are printed open, so the page has all of them
  printState.closed = Array.prototype.filter.call(document.querySelectorAll("details"), function(d) { return !d.open; });
  printState.closed.forEach(function(d) { d.open = true; });
  var level = gantt.ext.zoom.getLevels()[gantt.ext.zoom.getCurrentLevel()];
  // The print dialog proposes the title as the file name
  if (level) document.title = printState.title + " (" + level.name + " view)";
  var root = document.documentElement;
  root.classList.add("printing");
  gantt.config.autosize = "xy";
  gantt.render();
  // The sections below the chart get its width, so the page lays out as it will be printed
  document.body.style.width = container.offsetWidth + "px";
  var margin = parseFloat(getComputedStyle(document.body).marginLeft) || 0;
  var width = container.offsetWidth + 2 * margin;
  var height = Math.max(root.scrollHeight, document.body.getBoundingClientRect().bottom + window.scrollY + margin);
  var scale = Math.min(1, PDF_MAX_SIDE / width, PDF_MAX_SIDE / height);
  if (scale < 1) root.style.zoom = scale;
  printPageStyle.textContent = "@page { size: " + Math.ceil(width * scale) + "px " +
    Math.ceil(height * scale) + "px; margin: 0; }";
}
function restoreAfterPrint() {
  if (!printState) return;
  var state = printState;
  printState = null;
  state.closed.forEach(function(d) { d.open = false; });
  printPageStyle.textContent = "";
  document.documentElement.style.zoom = "";
  document.documentElement.classList.remove("printing");
  document.body.style.width = "";
  document.title = state.title;
  gantt.config.autosize = false;
  var container = document.getElementById("gantt_here");
  container.style.width = "";
  container.style.height = state.height;
  // Only a new layout brings back the scrollbars that the automatic size took away
  gantt.resetLayout();
  attachMouseRuler();
  fitHeight();
  gantt.scrollTo(state.x, state.y);
}
window.addEventListener("beforeprint", preparePrint);
window.addEventListener("afterprint", restoreAfterPrint);
function exportPdf() {
  preparePrint();
  window.print();
}
gantt.init("gantt_here");
// The plan starts open work at the moment the chart was made, so the marker is there too
gantt.addMarker({ start_date: nowMoment, css: "today-marker", text: gantt.date.date_to_str("%M-%d")(nowMoment) });
// The mouse ruler: a vertical line under the mouse over the timeline. A new layout, as after printing,
// has a new timeline, so this runs again then.
function attachMouseRuler() {
  var ruler = document.createElement("div");
  ruler.id = "mouse-ruler";
  var taskArea = gantt.$task;
  taskArea.style.position = "relative";
  taskArea.appendChild(ruler);
  taskArea.addEventListener("mousemove", function(e) {
    var rect = taskArea.getBoundingClientRect();
    // The ruler scrolls with the timeline, so its position counts from the start of the timeline, not the visible edge
    ruler.style.left = (e.clientX - rect.left + taskArea.scrollLeft) + "px";
    ruler.style.display = "block";
  });
  taskArea.addEventListener("mouseleave", function() {
    ruler.style.display = "none";
  });
}
attachMouseRuler();
// The info popup of a story or epic. It shows over a bar and over the title in the Story column, but not
// over the text next to a bar or over a badge, which have their own tooltips. It is placed under the row
// and follows the mouse along the row.
(function() {
  var container = document.getElementById("gantt_here");
  var popup = document.createElement("div");
  popup.id = "task-popup";
  popup.className = "gantt_tooltip";
  document.body.appendChild(popup);
  var shownId = null;
  function hide() {
    popup.classList.remove("shown");
    shownId = null;
  }
  // A mark of a holiday or of days off in the date header: its text, under the header
  function showMark(mark, e) {
    var tip = mark.getAttribute("data-mark-tip");
    if (shownId !== tip) {
      popup.innerHTML = "<div>" + escapeText(tip).replace(/\n/g, "<br/>") + "</div>";
      popup.classList.add("shown");
      shownId = tip;
    }
    var scaleBox = gantt.$task_scale.getBoundingClientRect();
    var left = Math.min(e.clientX + 12, window.innerWidth - popup.offsetWidth - 8);
    popup.style.left = Math.max(8, left) + "px";
    popup.style.top = scaleBox.bottom + 4 + "px";
  }
  container.addEventListener("mousemove", function(e) {
    var mark = e.target.closest("[data-mark-tip]");
    if (mark && mark.getAttribute("data-mark-tip")) return showMark(mark, e);
    var spot = e.target.closest(".gantt_task_line, .gantt_grid_data .gantt_cell[data-column-name='text']");
    if (!spot || e.target.closest(".gantt_side_content, .field-badge, .tree-buttons")) return hide();
    var id = spot.closest("[data-task-id]").getAttribute("data-task-id");
    if (!gantt.isTaskExists(id)) return hide();
    if (id !== shownId) {
      var task = gantt.getTask(id);
      var html = gantt.templates.tooltip_text(task.start_date, task.end_date, task);
      if (!html) return hide();
      // One block, so that the column layout of gantt_tooltip does not turn each <br/> into a line of its own
      popup.innerHTML = "<div>" + html + "</div>";
      popup.classList.add("shown");
      shownId = id;
    }
    var row = container.querySelector('.gantt_row[data-task-id="' + id + '"]') || spot;
    var rowBox = row.getBoundingClientRect();
    var gap = 4;
    var top = rowBox.bottom + gap;
    // Above the row when there is no room under it
    if (top + popup.offsetHeight > window.innerHeight) top = rowBox.top - gap - popup.offsetHeight;
    var left = Math.min(e.clientX + 12, window.innerWidth - popup.offsetWidth - 8);
    popup.style.left = Math.max(8, left) + "px";
    popup.style.top = top + "px";
  });
  container.addEventListener("mouseleave", hide);
  gantt.attachEvent("onGanttScroll", hide);
})();
// Mark both halves of the row under the mouse, the grid row and the timeline row, with row-hover
(function() {
  var container = document.getElementById("gantt_here");
  var hoverId = null;
  function markRow(id) {
    hoverId = id;
    container.querySelectorAll(".row-hover").forEach(function(el) { el.classList.remove("row-hover"); });
    if (id === null) return;
    container.querySelectorAll('.gantt_row[data-task-id="' + id + '"], .gantt_task_row[data-task-id="' + id + '"]')
      .forEach(function(el) { el.classList.add("row-hover"); });
  }
  container.addEventListener("mouseover", function(e) {
    var el = e.target.closest("[data-task-id]");
    var id = el ? el.getAttribute("data-task-id") : null;
    if (id !== hoverId) markRow(id);
  });
  container.addEventListener("mouseleave", function() { markRow(null); });
  // A redraw makes new row elements, so mark the row under the mouse again
  gantt.attachEvent("onDataRender", function() { if (hoverId !== null) markRow(hoverId); });
})();
gantt.parse({ data: DATA.tasks, links: DATA.links });
initComparePlan();
buildMemberFilter();
applyFilters();
(function() {
  var svg = document.getElementById("trend-svg");
  if (!svg) return;
  function highlight(epic) {
    svg.classList.toggle("highlighting", !!epic);
    svg.querySelectorAll(".trend-series").forEach(function(g) {
      g.classList.toggle("active", g.getAttribute("data-epic") === epic);
    });
  }
  document.querySelectorAll(".trend-legend-item, #trend-svg .trend-series").forEach(function(el) {
    el.addEventListener("mouseenter", function() { highlight(el.getAttribute("data-epic")); });
    el.addEventListener("mouseleave", function() { highlight(null); });
  });
})();
document.getElementById("gantt_here").addEventListener("click", function(e) {
  var bar = e.target.closest(".gantt_task_line");
  // The labels next to a bar are inside its element, but only the bar itself opens the story
  if (!bar || e.target.closest(".gantt_side_content")) return;
  var id = bar.getAttribute("task_id");
  if (!id) return;
  try {
    var task = gantt.getTask(id);
    if (task.story_key) {
      window.open(DATA.jiraUrl + "/browse/" + encodeURIComponent(task.story_key), "_blank", "noopener");
    }
  } catch(ex) {}
});
