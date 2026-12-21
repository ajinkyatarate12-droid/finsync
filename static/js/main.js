/* main.js - Shared UI interactions: sidebar, modals, password toggles, toasts, dark mode */

document.addEventListener("DOMContentLoaded", () => {
  if (window.lucide) {
    window.lucide.createIcons();
  }

  // Mobile sidebar drawer
  const menuBtn = document.getElementById("mobileMenuBtn");
  const sidebar = document.getElementById("appSidebar");
  if (menuBtn && sidebar) {
    menuBtn.addEventListener("click", () => {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
      if (
        sidebar.classList.contains("open") &&
        !sidebar.contains(e.target) &&
        !menuBtn.contains(e.target)
      ) {
        sidebar.classList.remove("open");
      }
    });
  }

  // Password visibility toggle buttons
  document.querySelectorAll(".toggle-password-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-target");
      const input = document.getElementById(targetId);
      if (!input) return;
      input.type = input.type === "password" ? "text" : "password";
      btn.setAttribute(
        "aria-label",
        input.type === "text" ? "Hide password" : "Show password"
      );
    });
  });

  // Dark mode toggle
  const darkBtn = document.getElementById("darkModeBtn");
  if (darkBtn) {
    darkBtn.addEventListener("click", async () => {
      document.body.classList.toggle("dark-mode");
      const csrfMeta = document.querySelector('meta[name="csrf-token"]');
      try {
        await fetch("/toggle-dark-mode", {
          method: "POST",
          headers: {
            "X-CSRFToken": csrfMeta ? csrfMeta.getAttribute("content") : "",
          },
        });
      } catch (_) {
        // Fallback silently if offline
      }
    });
  }

  // Auto-dismiss flash toasts after 5.5 seconds
  document.querySelectorAll(".toast[data-auto-dismiss]").forEach((toast) => {
    setTimeout(() => {
      toast.style.opacity = "0";
      setTimeout(() => toast.remove(), 250);
    }, 5500);
  });

  // Loading indicator on submit for forms opting in
  document.querySelectorAll("form[data-loading]").forEach((form) => {
    form.addEventListener("submit", () => {
      const btn = form.querySelector('button[type="submit"]');
      if (btn && !btn.disabled) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner"></span> Processing...';
      }
    });
  });

  // Floating Local AI Financial Assistant
  const fab = document.getElementById("assistantFab");
  const panel = document.getElementById("assistantPanel");
  const closeBtn = document.getElementById("assistantClose");
  const form = document.getElementById("assistantForm");
  const input = document.getElementById("assistantInput");
  const messagesBox = document.getElementById("assistantMessages");

  if (fab && panel) {
    fab.addEventListener("click", () => {
      panel.classList.toggle("open");
      if (panel.classList.contains("open") && input) input.focus();
    });
    if (closeBtn) {
      closeBtn.addEventListener("click", () => panel.classList.remove("open"));
    }

    const askAssistant = async (questionText) => {
      const q = (questionText || "").trim();
      if (!q || !messagesBox) return;

      const userBubble = document.createElement("div");
      userBubble.className = "assistant-msg assistant-user";
      userBubble.textContent = q;
      messagesBox.appendChild(userBubble);
      messagesBox.scrollTop = messagesBox.scrollHeight;

      const csrfMeta = document.querySelector('meta[name="csrf-token"]');
      try {
        const res = await fetch("/assistant/ask", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfMeta ? csrfMeta.getAttribute("content") : "",
          },
          body: JSON.stringify({ question: q }),
        });
        const data = await res.json();
        const botBubble = document.createElement("div");
        botBubble.className = "assistant-msg assistant-bot";
        botBubble.textContent = (data.reply || "Sorry, I could not analyze that.").replace(/\*\*/g, "");
        messagesBox.appendChild(botBubble);
      } catch (_) {
        const errBubble = document.createElement("div");
        errBubble.className = "assistant-msg assistant-bot";
        errBubble.textContent = "Unable to reach FinSync local assistant right now.";
        messagesBox.appendChild(errBubble);
      }
      messagesBox.scrollTop = messagesBox.scrollHeight;
    };

    if (form && input) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const val = input.value;
        input.value = "";
        askAssistant(val);
      });
    }

    document.querySelectorAll(".assistant-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        askAssistant(chip.getAttribute("data-q") || chip.textContent);
      });
    });
  }
});

function openModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add("open");
}

function closeModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove("open");
}

function showToast(message, category = "info") {
  const stack = document.getElementById("toastStack");
  if (!stack) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${category}`;
  const span = document.createElement("span");
  span.textContent = message;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.style.cssText =
    "background:none;border:none;cursor:pointer;color:var(--text-muted);font-weight:bold;";
  closeBtn.innerHTML = "&times;";
  closeBtn.onclick = () => toast.remove();
  toast.appendChild(span);
  toast.appendChild(closeBtn);
  stack.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    setTimeout(() => toast.remove(), 250);
  }, 5500);
}

window.openModal = openModal;
window.closeModal = closeModal;
window.showToast = showToast;
