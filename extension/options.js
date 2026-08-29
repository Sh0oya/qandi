const portField = document.getElementById("port");
const tokenField = document.getElementById("token");
const status = document.getElementById("status");

function show(message, ok) {
  status.textContent = message;
  status.className = ok ? "ok" : "ko";
}

chrome.storage.local.get({ port: 8765, token: "" }).then((saved) => {
  portField.value = saved.port;
  tokenField.value = saved.token;
});

document.getElementById("save").addEventListener("click", async () => {
  const port = parseInt(portField.value, 10) || 8765;
  const token = tokenField.value.trim();
  await chrome.storage.local.set({ port, token });

  if (!token) {
    show("Token vide. Lance `python -m cvgen token` pour le recuperer.", false);
    return;
  }

  try {
    const response = await fetch(`http://127.0.0.1:${port}/health`);
    if (!response.ok) {
      show(`Le serveur repond ${response.status}.`, false);
      return;
    }
    const data = await response.json();
    show(`Enregistre. Serveur joignable, ${data.queue} job(s) en file.`, true);
  } catch (error) {
    show(
      "Enregistre, mais le serveur ne repond pas.\n" +
      "Lance `python -m cvgen serve` dans le dossier du projet.",
      false
    );
  }
});
