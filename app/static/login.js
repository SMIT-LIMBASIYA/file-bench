const form = document.getElementById("login"), error = document.getElementById("error");
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  error.textContent = "";
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: form.password.value }) });
    if (r.ok) return location.replace("/");
    error.textContent = (await r.json()).error || "Sign-in didn't work.";
  } catch { error.textContent = "The server can't be reached. Check your connection."; }
  form.password.select();
  if (!matchMedia("(prefers-reduced-motion:reduce)").matches) form.animate([0, -9, 7, -4, 0].map((x) => ({ transform: `translateX(${x}px)` })), 320);
});
