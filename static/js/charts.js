/* charts.js - Chart.js rendering helpers for Dashboard, Analytics, and UPI Tracker */

window._finSyncCharts = window._finSyncCharts || {};

function _destroyChartIfExists(key) {
  if (window._finSyncCharts[key]) {
    window._finSyncCharts[key].destroy();
    delete window._finSyncCharts[key];
  }
}

function renderFinSyncDashboardCharts(payload) {
  if (!window.Chart || !payload) return;

  const palette = [
    "#2563EB", "#16A34A", "#F59E0B", "#DC2626", "#8B5CF6",
    "#0EA5E9", "#EC4899", "#14B8A6", "#64748B"
  ];

  // 1. Monthly Income vs Expenses
  const monthlyCtx = document.getElementById("chartMonthlyIncomeExpense");
  if (monthlyCtx) {
    _destroyChartIfExists("monthly");
    window._finSyncCharts.monthly = new Chart(monthlyCtx, {
      type: "bar",
      data: {
        labels: payload.monthly.labels,
        datasets: [
          {
            label: "Income (₹)",
            data: payload.monthly.income,
            backgroundColor: "#16A34A",
            borderRadius: 6,
          },
          {
            label: "Expenses (₹)",
            data: payload.monthly.expenses,
            backgroundColor: "#DC2626",
            borderRadius: 6,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }

  // 2. Category-wise Expense Distribution
  const catCtx = document.getElementById("chartCategoryDistribution");
  if (catCtx) {
    _destroyChartIfExists("categories");
    window._finSyncCharts.categories = new Chart(catCtx, {
      type: "doughnut",
      data: {
        labels: payload.categories.labels.length ? payload.categories.labels : ["No Data"],
        datasets: [
          {
            data: payload.categories.values.length ? payload.categories.values : [1],
            backgroundColor: payload.categories.values.length ? palette : ["#CBD5E1"],
            borderWidth: 0,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  }

  // 3. Weekly Spending Trends
  const weeklyCtx = document.getElementById("chartWeeklyTrends");
  if (weeklyCtx) {
    _destroyChartIfExists("weekly");
    window._finSyncCharts.weekly = new Chart(weeklyCtx, {
      type: "line",
      data: {
        labels: payload.weekly.labels,
        datasets: [
          {
            label: "Weekly Spending (₹)",
            data: payload.weekly.values,
            borderColor: "#2563EB",
            backgroundColor: "rgba(37, 99, 235, 0.14)",
            fill: true,
            tension: 0.35,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }

  // 4. UPI vs Bank Payment Comparison
  const splitCtx = document.getElementById("chartPaymentComparison");
  if (splitCtx) {
    _destroyChartIfExists("split");
    window._finSyncCharts.split = new Chart(splitCtx, {
      type: "pie",
      data: {
        labels: payload.payment_split.labels,
        datasets: [
          {
            data: payload.payment_split.values,
            backgroundColor: ["#2563EB", "#0F172A", "#F59E0B", "#16A34A"],
            borderWidth: 0,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  }

  // 5. Monthly Savings Trends
  const savingsCtx = document.getElementById("chartMonthlySavings");
  if (savingsCtx) {
    _destroyChartIfExists("savings");
    window._finSyncCharts.savings = new Chart(savingsCtx, {
      type: "line",
      data: {
        labels: payload.monthly.labels,
        datasets: [
          {
            label: "Net Savings (₹)",
            data: payload.monthly.savings,
            borderColor: "#16A34A",
            backgroundColor: "rgba(22, 163, 74, 0.14)",
            fill: true,
            tension: 0.3,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }

  // 6. Daily Transaction Activity
  const dailyCtx = document.getElementById("chartDailyActivity");
  if (dailyCtx) {
    _destroyChartIfExists("daily");
    window._finSyncCharts.daily = new Chart(dailyCtx, {
      type: "bar",
      data: {
        labels: payload.daily.labels,
        datasets: [
          {
            label: "Daily Spend (₹)",
            data: payload.daily.amounts,
            backgroundColor: "#2563EB",
            borderRadius: 5,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }
}

window.renderFinSyncDashboardCharts = renderFinSyncDashboardCharts;
