// Both versions have the same function names, so the screens work with either one
const auth = USE_MOCK ? mockAuth : realAuth;
const api = USE_MOCK ? mockApi : realApi;

const ERROR_TEXT = {
  UsernameExistsException: "כבר יש חשבון עם האימייל הזה. אפשר להתחבר.",
  InvalidPasswordException: "הסיסמה צריכה לפחות 8 תווים, עם אות גדולה, אות קטנה, מספר ותו מיוחד.",
  CodeMismatchException: "הקוד לא נכון. כדאי לבדוק שוב את המייל.",
  ExpiredCodeException: "הקוד פג תוקף. אפשר לבקש קוד חדש.",
  LimitExceededException: "היו יותר מדי ניסיונות. כדאי לחכות מעט ולנסות שוב.",
  TooManyRequestsException: "היו יותר מדי ניסיונות. כדאי לחכות מעט ולנסות שוב.",
  SessionExpired: "צריך להתחבר מחדש.",
  NetworkError: "לא הצלחנו להגיע לשרת. כדאי לבדוק את החיבור ולנסות שוב.",
  NotAuthorizedException: "האימייל או הסיסמה לא נכונים.",
  OrderNotFound: "ההזמנה לא נמצאה.",
  InvalidOrder: "צריך למלא שם לקוח, תיאור ומחיר של 0 ומעלה."
};

let pendingEmail = "";
let shownOrders = 0; // how many orders are in the list now
let currentOrder = null; // the order on the details or edit screen, null when creating

function el(id) {
  return document.getElementById(id);
}

function showScreen(name) {
  document.querySelectorAll(".screen").forEach(screen => {
    screen.hidden = screen.id !== "screen-" + name;
  });
  el("user-area").hidden = ["signin", "signup", "confirm"].includes(name);
  showMessage("");
}

function showMessage(text, type = "error") {
  el("message").textContent = text;
  el("message").className = "message " + type;
  el("message").hidden = !text;
}

function showError(error) {
  showMessage(ERROR_TEXT[error.name] || "משהו השתבש. אפשר לנסות שוב.");
}

// Runs a form action: blocks double clicks and shows errors
function onSubmit(formId, action) {
  const form = el(formId);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    showMessage("");
    try {
      await action(new FormData(form));
      form.reset();
    } catch (error) {
      showError(error);
    } finally {
      button.disabled = false;
    }
  });
}

function readEmail(data) {
  return data.get("email").trim().toLowerCase();
}

function openConfirm(email) {
  pendingEmail = email;
  el("confirm-email").textContent = email;
  showScreen("confirm");
}

onSubmit("form-signup", async data => {
  const email = readEmail(data);
  await auth.signUp(email, data.get("password"));
  openConfirm(email);
});

onSubmit("form-confirm", async data => {
  await auth.confirm(pendingEmail, data.get("code").trim());
  showScreen("signin");
  showMessage("החשבון אומת. עכשיו אפשר להתחבר.", "success");
});

el("resend-code").addEventListener("click", async () => {
  const button = el("resend-code");
  button.disabled = true;
  try {
    await auth.resendCode(pendingEmail);
    showMessage("שלחנו קוד חדש.", "success");
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});

onSubmit("form-signin", async data => {
  const email = readEmail(data);
  try {
    await auth.signIn(email, data.get("password"));
  } catch (error) {
    if (error.name !== "UserNotConfirmedException") throw error;
    openConfirm(email);
    return;
  }
  enterApp(email);
});

function enterApp(email) {
  el("user-email").textContent = email;
  openOrders();
  updateNotifications(api.getNotifications);
}

function leaveApp() {
  auth.signOut();
  currentOrder = null;
  el("orders-body").replaceChildren();
  showScreen("signin");
}

// Called by api.js when the token is missing or no longer valid
function sessionExpired() {
  leaveApp();
  showMessage(ERROR_TEXT.SessionExpired);
}

el("signout").addEventListener("click", leaveApp);

document.querySelectorAll("[data-go]").forEach(button => {
  button.addEventListener("click", () => showScreen(button.dataset.go));
});

function formatDate(iso) {
  return new Date(iso).toLocaleString("he-IL", { dateStyle: "short", timeStyle: "short" });
}

function formatPrice(price) {
  return new Intl.NumberFormat("he-IL", { style: "currency", currency: "ILS" }).format(price);
}

function openOrders(message = "") {
  currentOrder = null;
  showScreen("orders");
  showMessage(message, "success");
  resetReport();
  resetImport();
  loadOrders();
}

async function loadOrders() {
  el("orders-table").hidden = true;
  el("orders-status").hidden = false;
  el("orders-status").textContent = "טוען הזמנות…";
  try {
    const orders = await api.listOrders();
    renderOrders(orders);
  } catch (error) {
    el("orders-status").textContent = "לא הצלחנו לטעון את ההזמנות. אפשר לנסות שוב.";
  }
}

function renderOrders(orders) {
  shownOrders = orders.length;
  const rows = orders.map(order => {
    const row = document.createElement("tr");
    const values = [
      order.customer_name,
      order.product_description,
      formatPrice(order.price),
      formatDate(order.creation_date)
    ];
    values.forEach(value => {
      const cell = document.createElement("td");
      cell.textContent = value; // textContent, so text from users never runs as HTML
      row.append(cell);
    });
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link";
    button.textContent = "פרטים";
    button.setAttribute("aria-label", "פרטי ההזמנה של " + order.customer_name);
    button.addEventListener("click", () => openDetails(order.order_id));
    const actions = document.createElement("td");
    actions.append(button);
    row.append(actions);
    return row;
  });
  el("orders-body").replaceChildren(...rows);
  el("orders-table").hidden = orders.length === 0;
  el("orders-status").hidden = orders.length > 0;
  el("orders-status").textContent = "עוד אין הזמנות.";
}

async function openDetails(orderId) {
  showMessage("");
  try {
    showDetails(await api.getOrder(orderId));
  } catch (error) {
    showError(error);
  }
}

function showDetails(order) {
  currentOrder = order;
  const fields = [
    ["לקוח", order.customer_name],
    ["מוצר", order.product_description],
    ["מחיר", formatPrice(order.price)],
    ["נוצרה", formatDate(order.creation_date)],
    ["עודכנה", formatDate(order.last_modified_date)],
    ["מספר הזמנה", order.order_id.slice(0, 8)] // the start of the id, as in the email and the report
  ];
  el("details-list").replaceChildren(...fields.flatMap(([name, value]) => {
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = name;
    detail.textContent = value;
    return [term, detail];
  }));
  showScreen("details");
}

// One form for both actions: with an order it edits, without one it creates
function openForm(order) {
  currentOrder = order;
  const form = el("form-order");
  form.reset();
  if (order) {
    form.elements.customer_name.value = order.customer_name;
    form.elements.product_description.value = order.product_description;
    form.elements.price.value = order.price;
  }
  el("form-title").textContent = order ? "עריכת הזמנה" : "הזמנה חדשה";
  showScreen("form");
}

onSubmit("form-order", async data => {
  const fields = {
    customer_name: data.get("customer_name").trim(),
    product_description: data.get("product_description").trim(),
    price: Number(data.get("price"))
  };
  if (currentOrder) {
    showDetails(await api.updateOrder(currentOrder.order_id, fields));
    showMessage("ההזמנה עודכנה.", "success");
  } else {
    await api.createOrder(fields);
    openOrders("ההזמנה נוצרה.");
  }
});

el("new-order").addEventListener("click", () => openForm(null));
el("edit-order").addEventListener("click", () => openForm(currentOrder));
el("back-to-list").addEventListener("click", () => openOrders());
el("cancel-form").addEventListener("click", () => {
  if (currentOrder) showDetails(currentOrder);
  else openOrders();
});

el("delete-order").addEventListener("click", () => {
  el("delete-name").textContent = currentOrder.customer_name;
  el("delete-dialog").showModal();
});
el("cancel-delete").addEventListener("click", () => el("delete-dialog").close());
el("confirm-delete").addEventListener("click", async () => {
  const button = el("confirm-delete");
  button.disabled = true;
  try {
    await api.deleteOrder(currentOrder.order_id);
    openOrders("ההזמנה נמחקה.");
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
    el("delete-dialog").close();
  }
});

const NOTIFY_TEXT = {
  not_subscribed: "אפשר לקבל מייל בכל פעם שהזמנה נמחקת.",
  pending: "שלחנו מייל לאישור. ההתראות יתחילו אחרי לחיצה על הקישור שבתוכו, והעמוד יתעדכן לבד. עד אז אי אפשר לבטל אותן.",
  subscribed: "ההתראות פעילות. יישלח מייל בכל מחיקה של הזמנה."
};
const notifyButtons = ["subscribe", "unsubscribe", "check-again", "resend"].map(el);
let notifyStatus = "";

function showNotifyStatus(status) {
  notifyStatus = status;
  el("notify-status").textContent = NOTIFY_TEXT[status];
  el("subscribe").hidden = status !== "not_subscribed";
  el("unsubscribe").hidden = status !== "subscribed";
  el("resend").hidden = status !== "pending";
  el("check-again").hidden = true; // shown only after an error
}

// Every notification action returns the new status, so they all share this function
async function updateNotifications(action) {
  notifyButtons.forEach(button => { button.disabled = true; });
  try {
    showNotifyStatus(await action());
  } catch (error) {
    el("notify-status").textContent = "הפעולה לא הצליחה. אפשר לנסות שוב.";
    if (notifyButtons.every(button => button.hidden)) el("check-again").hidden = false;
  } finally {
    notifyButtons.forEach(button => { button.disabled = false; });
  }
}

// The user confirms in the email, outside the website. So while the status is pending,
// check every 10 seconds and also when the user returns to this tab.
async function checkPending() {
  if (notifyStatus !== "pending" || document.hidden || el("screen-orders").hidden) return;
  try {
    const status = await api.getNotifications();
    if (status !== "pending") showNotifyStatus(status);
  } catch (error) {
    // The next check will try again
  }
}
setInterval(checkPending, 10000);
document.addEventListener("visibilitychange", checkPending);

el("subscribe").addEventListener("click", () => updateNotifications(api.subscribe));
el("resend").addEventListener("click", () => updateNotifications(api.subscribe));
el("check-again").addEventListener("click", () => updateNotifications(api.getNotifications));
el("unsubscribe").addEventListener("click", () => updateNotifications(api.unsubscribe));

function resetReport() {
  el("report-status").textContent = "קובץ PDF עם ההזמנות שנמחקו בחודש האחרון.";
  el("report-link").hidden = true;
}

el("create-report").addEventListener("click", async () => {
  const button = el("create-report");
  button.disabled = true;
  el("report-link").hidden = true;
  el("report-status").textContent = "מכין את הדוח…";
  try {
    const report = await api.createReport();
    if (report.url) {
      el("report-link").href = report.url;
      el("report-link").hidden = false;
      el("report-status").textContent = "הדוח מוכן. הקישור תקף לשעה.";
    } else {
      el("report-status").textContent = "לא נמצאו הזמנות שנמחקו.";
    }
  } catch (error) {
    el("report-status").textContent = "לא הצלחנו להפיק את הדוח. אפשר לנסות שוב.";
  } finally {
    button.disabled = false;
  }
});

const EXAMPLE_CSV = "customer_name,product_description,price\r\n"
  + "דנה לוי,שולחן עץ,1850\r\n"
  + "יוסי כהן,מנורת שולחן,99.90\r\n";
// The hidden character at the start tells Excel that the file is in UTF-8, so Hebrew is shown correctly
el("import-example").href = URL.createObjectURL(new Blob(["\ufeff" + EXAMPLE_CSV], { type: "text/csv" }));

// Excel in Hebrew may save a CSV file as windows-1255 instead of UTF-8
async function readCsv(file) {
  const bytes = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch (error) {
    return new TextDecoder("windows-1255").decode(bytes);
  }
}

function rowErrorText(error) {
  if (error === "customer_name is empty") return "חסר שם לקוח";
  if (error === "product_description is empty") return "חסר תיאור מוצר";
  if (error.startsWith("price")) return "המחיר צריך להיות מספר של 0 ומעלה";
  if (error.includes("longer than")) return "הטקסט ארוך מדי";
  return "ההזמנה לא נשמרה, כדאי לנסות שוב";
}

const importForm = el("form-import");
const dropZone = el("drop-zone");

function showChosenFile() {
  const file = importForm.elements.file.files[0];
  el("file-name").textContent = file ? file.name : "בחירת קובץ או גרירה לכאן";
  importForm.querySelector("button").disabled = !file;
}

importForm.elements.file.addEventListener("change", showChosenFile);
["dragenter", "dragover"].forEach(name => dropZone.addEventListener(name, event => {
  event.preventDefault();
  dropZone.classList.add("over");
}));
["dragleave", "drop"].forEach(name => dropZone.addEventListener(name, event => {
  event.preventDefault();
  dropZone.classList.remove("over");
}));
dropZone.addEventListener("drop", event => {
  importForm.elements.file.files = event.dataTransfer.files;
  showChosenFile();
});

// The orders are saved in the background, so check the list until all of them appear
async function waitForImport(expected) {
  for (let attempt = 0; attempt < 10; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 2000));
    if (el("screen-orders").hidden) return;
    try {
      renderOrders(await api.listOrders());
    } catch (error) {
      return;
    }
    if (shownOrders >= expected) return;
  }
}

function resetImport() {
  importForm.reset();
  showChosenFile();
  el("import-status").textContent = "";
  el("import-rejected").replaceChildren();
}

importForm.addEventListener("submit", async event => {
  event.preventDefault();
  const file = importForm.elements.file.files[0];
  const before = shownOrders;
  resetImport(); // also disables the button until another file is chosen
  el("import-status").textContent = "בודק את הקובץ…";
  try {
    const { accepted, rejected } = await api.importOrders(await readCsv(file));
    el("import-status").textContent = `הזמנות שהתקבלו: ${accepted}. שורות שנדחו: ${rejected.length}.`
      + (accepted > 0 ? " הרשימה תתעדכן תוך כמה שניות." : "");
    el("import-rejected").replaceChildren(...rejected.map(({ row, error }) => {
      const item = document.createElement("li");
      item.textContent = `שורה ${row}: ${rowErrorText(error)}`;
      return item;
    }));
    if (accepted > 0) waitForImport(before + accepted);
  } catch (error) {
    el("import-status").textContent = error.name === "InvalidOrder"
      ? "הקובץ לא מתאים. צריך את שלוש העמודות שבקובץ לדוגמה, ועד 100 הזמנות."
      : "הייבוא לא הצליח. אפשר לנסות שוב.";
  }
});

el("mock-banner").hidden = !USE_MOCK;
if (USE_MOCK) {
  // The demo user is filled in, so trying the website takes one click
  el("form-signin").elements.email.defaultValue = MOCK_USER.email;
  el("form-signin").elements.password.defaultValue = MOCK_USER.password;
  el("form-confirm").elements.code.defaultValue = MOCK_CODE;
}
showScreen("signin");
auth.restore().then(email => {
  if (email) enterApp(email);
});
