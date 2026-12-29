// Requests to API Gateway, used when USE_MOCK is false
function apiError(name) {
  const error = new Error(name);
  error.name = name;
  return error;
}

// All requests go through here, so the token is added in one place
async function apiRequest(method, path, body) {
  let token;
  try {
    token = await realAuth.getToken();
  } catch (error) {
    sessionExpired();
    throw apiError("SessionExpired");
  }

  const options = { method, headers: { Authorization: token } };
  if (body) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(CONFIG.API_URL + path, options);
  } catch (error) {
    throw apiError("NetworkError");
  }

  if (response.status === 401) {
    sessionExpired();
    throw apiError("SessionExpired");
  }
  if (response.status === 400) throw apiError("InvalidOrder");
  if (response.status === 404) throw apiError("OrderNotFound");
  if (!response.ok) throw apiError("ServerError");
  return response.json();
}

function orderPath(orderId) {
  return "/orders/" + encodeURIComponent(orderId);
}

const realApi = {
  listOrders: async () => (await apiRequest("GET", "/orders")).orders,
  getOrder: async orderId => (await apiRequest("GET", orderPath(orderId))).order,
  createOrder: async fields => (await apiRequest("POST", "/orders", fields)).order,
  updateOrder: async (orderId, fields) => (await apiRequest("PUT", orderPath(orderId), fields)).order,
  deleteOrder: orderId => apiRequest("DELETE", orderPath(orderId)),

  getNotifications: async () => (await apiRequest("GET", "/notifications")).status,
  subscribe: async () => (await apiRequest("POST", "/notifications")).status,
  unsubscribe: async () => (await apiRequest("DELETE", "/notifications")).status,

  importOrders: csv => apiRequest("POST", "/orders/import", { csv }),

  createReport: () => apiRequest("POST", "/reports")
};
