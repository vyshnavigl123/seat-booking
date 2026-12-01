// Countdown for holds + Confirm/Cancel buttons that call the JSON API.
// Idempotency: one key per hold, kept in sessionStorage, so a double click or a retry
// after a network error sends the SAME key and the server returns the same booking.

function csrfToken() {
  const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function idempotencyKey(reservationId) {
  const name = "idem-" + reservationId;
  let key = sessionStorage.getItem(name);
  if (!key) {
    key = crypto.randomUUID();
    sessionStorage.setItem(name, key);
  }
  return key;
}

async function callApi(url, headers) {
  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: Object.assign({ "X-CSRFToken": csrfToken() }, headers),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "Request failed (" + response.status + ")");
  }
}

function showError(message) {
  const box = document.getElementById("api-error");
  box.textContent = message;
  box.hidden = false;
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const id = button.closest("[data-reservation]").dataset.reservation;
  button.disabled = true;
  try {
    if (button.dataset.action === "confirm") {
      await callApi(`/api/reservations/${id}/confirm`, { "Idempotency-Key": idempotencyKey(id) });
    } else {
      await callApi(`/api/reservations/${id}/cancel`, {});
    }
    location.reload();
  } catch (error) {
    showError(error.message);
    button.disabled = false;
  }
});

function tick() {
  document.querySelectorAll("[data-expires-at]").forEach((el) => {
    const left = Math.max(0, Math.round((new Date(el.dataset.expiresAt) - Date.now()) / 1000));
    el.textContent = left > 0 ? ` ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left` : " expired";
    if (left === 0) {
      const confirm = el.closest("[data-reservation]").querySelector('[data-action="confirm"]');
      if (confirm) confirm.disabled = true;
    }
  });
}
tick();
setInterval(tick, 1000);
