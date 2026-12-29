// Fake Cognito and fake API, used only while USE_MOCK is true.
// The function names are the ones the real versions will have.
const MOCK_CODE = "123456";
const MOCK_USER = { email: "demo@example.com", password: "Demo123!" };

const mockUsers = {
  [MOCK_USER.email]: { sub: "business-a", password: MOCK_USER.password, confirmed: true }
};

const mockOrders = [
  {
    order_id: "a1", business_id: "business-a", business_email: "demo@example.com",
    customer_name: "דנה לוי", product_description: "שולחן עץ אלון, 160 ס״מ", price: 1850,
    creation_date: "2026-12-24T09:15:00Z", last_modified_date: "2026-12-24T09:15:00Z"
  },
  {
    order_id: "a2", business_id: "business-a", business_email: "demo@example.com",
    customer_name: "יוסי כהן", product_description: "זוג כיסאות בר", price: 640,
    creation_date: "2026-12-27T12:40:00Z", last_modified_date: "2026-12-27T12:40:00Z"
  },
  {
    order_id: "b1", business_id: "business-b", business_email: "other@example.com",
    customer_name: "לקוח של עסק אחר", product_description: "אסור שזה יופיע", price: 1,
    creation_date: "2026-12-26T10:00:00Z", last_modified_date: "2026-12-26T10:00:00Z"
  }
];

const mockDeleted = [];        // deleted orders, instead of the backups in S3
const mockNotifications = {};  // business_id -> "pending" or "subscribed"

let mockSession = null;

function mockDelay() {
  return new Promise(resolve => setTimeout(resolve, 400));
}

// Cognito errors are recognized by their name
function mockError(name) {
  const error = new Error(name);
  error.name = name;
  return error;
}

const mockAuth = {
  async signUp(email, password) {
    await mockDelay();
    if (mockUsers[email]) throw mockError("UsernameExistsException");
    const strong = password.length >= 8 && /[A-Z]/.test(password) && /[a-z]/.test(password)
      && /[0-9]/.test(password) && /[^A-Za-z0-9]/.test(password);
    if (!strong) throw mockError("InvalidPasswordException");
    mockUsers[email] = { sub: "business-" + Date.now(), password, confirmed: false };
  },

  async confirm(email, code) {
    await mockDelay();
    if (!mockUsers[email] || code !== MOCK_CODE) throw mockError("CodeMismatchException");
    mockUsers[email].confirmed = true;
  },

  async resendCode() {
    await mockDelay();
  },

  // The demo forgets everything on refresh, so there is nobody to restore
  async restore() {
    return null;
  },

  async signIn(email, password) {
    await mockDelay();
    const user = mockUsers[email];
    if (!user || user.password !== password) throw mockError("NotAuthorizedException");
    if (!user.confirmed) throw mockError("UserNotConfirmedException");
    mockSession = { sub: user.sub, email };
  },

  signOut() {
    mockSession = null;
  }
};

// Same rule as in the backend: another business gets "not found"
function mockFindOrder(orderId) {
  const order = mockOrders.find(item => item.order_id === orderId);
  if (!order || order.business_id !== mockSession.sub) throw mockError("OrderNotFound");
  return order;
}

function mockValidate(fields) {
  const validText = value => typeof value === "string" && value.trim() !== "";
  const validPrice = Number.isFinite(fields.price) && fields.price >= 0;
  if (!validText(fields.customer_name) || !validText(fields.product_description) || !validPrice) {
    throw mockError("InvalidOrder");
  }
}

// Format from the guidelines: 2026-12-27T14:00:00Z
function mockNow() {
  return new Date().toISOString().slice(0, 19) + "Z";
}

// A tiny one-page PDF, only so that the download button has a file
function mockPdf(text) {
  const content = `BT /F1 18 Tf 60 760 Td (${text}) Tj ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${content.length} >>\nstream\n${content}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = objects.map((object, index) => {
    const offset = pdf.length;
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return String(offset).padStart(10, "0") + " 00000 n \n";
  });
  const start = pdf.length;
  pdf += `xref\n0 6\n0000000000 65535 f \n${offsets.join("")}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${start}\n%%EOF`;
  return URL.createObjectURL(new Blob([pdf], { type: "application/pdf" }));
}

const mockApi = {
  async listOrders() {
    await mockDelay();
    return mockOrders
      .filter(order => order.business_id === mockSession.sub)
      .sort((a, b) => b.creation_date.localeCompare(a.creation_date));
  },

  async getOrder(orderId) {
    await mockDelay();
    return { ...mockFindOrder(orderId) };
  },

  async createOrder(fields) {
    await mockDelay();
    mockValidate(fields);
    const now = mockNow();
    const order = {
      ...fields,
      order_id: "mock-" + Date.now(),
      business_id: mockSession.sub,
      business_email: mockSession.email,
      creation_date: now,
      last_modified_date: now
    };
    mockOrders.push(order);
    return { ...order };
  },

  async updateOrder(orderId, fields) {
    await mockDelay();
    const order = mockFindOrder(orderId);
    mockValidate(fields);
    Object.assign(order, fields, { last_modified_date: mockNow() });
    return { ...order };
  },

  async deleteOrder(orderId) {
    await mockDelay();
    const order = mockFindOrder(orderId);
    mockOrders.splice(mockOrders.indexOf(order), 1);
    mockDeleted.push(order);
  },

  // A simple version of the real check, without commas inside a value
  async importOrders(csv) {
    await mockDelay();
    const columns = ["customer_name", "product_description", "price"];
    const [header, ...lines] = csv.trim().split(/\r?\n/).map(line => line.split(",").map(value => value.trim()));
    if (!columns.every(name => header.includes(name)) || lines.length === 0 || lines.length > 100) {
      throw mockError("InvalidOrder");
    }
    const { sub, email } = mockSession;
    const rejected = [];
    const accepted = [];
    lines.forEach((values, index) => {
      const [customer_name, product_description, price] = columns.map(name => values[header.indexOf(name)] || "");
      let error = "";
      if (!customer_name) error = "customer_name is empty";
      else if (!product_description) error = "product_description is empty";
      else if (!/^\d{1,9}(\.\d{1,2})?$/.test(price)) error = "price must be a number that is 0 or more";
      if (error) {
        rejected.push({ row: index + 2, error });
        return;
      }
      const now = mockNow();
      accepted.push({
        order_id: `mock-${Date.now()}-${index}`, business_id: sub, business_email: email,
        customer_name, product_description, price: Number(price), creation_date: now, last_modified_date: now
      });
    });
    setTimeout(() => mockOrders.push(...accepted), 1000); // the queue saves them a moment later
    return { accepted: accepted.length, rejected };
  },

  // In the demo, checking again counts as clicking the link in the email
  async getNotifications() {
    await mockDelay();
    const id = mockSession.sub;
    if (mockNotifications[id] === "pending") mockNotifications[id] = "subscribed";
    return mockNotifications[id] || "not_subscribed";
  },

  async subscribe() {
    await mockDelay();
    const id = mockSession.sub;
    if (mockNotifications[id] !== "subscribed") mockNotifications[id] = "pending";
    return mockNotifications[id];
  },

  async unsubscribe() {
    await mockDelay();
    delete mockNotifications[mockSession.sub];
    return "not_subscribed";
  },

  async createReport() {
    await mockDelay();
    const count = mockDeleted.filter(order => order.business_id === mockSession.sub).length;
    if (count === 0) return { message: "No deleted orders found" };
    return { url: mockPdf(`Demo report - deleted orders: ${count}`) };
  }
};
