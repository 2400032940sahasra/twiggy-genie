(() => {
  const config = window.TWIGGY_CONFIG || {};
  const apiUrl = (config.apiUrl || "http://127.0.0.1:8000").replace(/\/$/, "");
  const mcpUrl = config.mcpUrl || "http://127.0.0.1:8001/mcp";
  const $ = (selector) => document.querySelector(selector);
  const state = {
    token: sessionStorage.getItem("twiggy_token"),
    profile: null,
    signup: false,
    mcpReady: false,
    mcpPromise: null,
    mcpSession: null,
    mcpProtocol: null,
    rpcId: 0,
    confirmation: null,
    lastOrderId: null,
    activities: []
  };

  async function api(path, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    const response = await fetch(`${apiUrl}${path}`, {
      ...options,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body)
    });
    const text = await response.text();
    let data = {};
    if (text) {
      try { data = JSON.parse(text); } catch { data = { detail: text }; }
    }
    if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
    return data;
  }

  function parseMcpResponse(text) {
    const lines = text.split(/\r?\n/);
    const payload = lines.filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trim()).filter(Boolean).pop();
    if (payload) return JSON.parse(payload);
    return text ? JSON.parse(text) : null;
  }

  async function mcpRequest(method, params, notification = false) {
    const body = {
      jsonrpc: "2.0",
      method,
      ...(notification ? {} : { id: ++state.rpcId }),
      ...(params === undefined ? {} : { params })
    };
    const headers = {
      "Accept": "application/json, text/event-stream",
      "Content-Type": "application/json",
      "Authorization": `Bearer ${state.token}`
    };
    if (state.mcpSession) headers["Mcp-Session-Id"] = state.mcpSession;
    if (state.mcpProtocol) headers["Mcp-Protocol-Version"] = state.mcpProtocol;
    const response = await fetch(mcpUrl, {
      method: "POST",
      headers,
      body: JSON.stringify(body)
    });
    const sessionId = response.headers.get("Mcp-Session-Id");
    const protocol = response.headers.get("Mcp-Protocol-Version");
    if (sessionId) state.mcpSession = sessionId;
    if (protocol) state.mcpProtocol = protocol;
    if (!response.ok && response.status !== 202) {
      const text = await response.text();
      let detail = `MCP request failed (${response.status})`;
      try { detail = JSON.parse(text).detail || detail; } catch {}
      throw new Error(detail);
    }
    if (notification || response.status === 202) return null;
    const result = parseMcpResponse(await response.text());
    if (result && result.error) throw new Error(result.error.message || "MCP request failed");
    return result ? result.result : null;
  }

  async function initializeMcp() {
    if (state.mcpReady) return;
    if (state.mcpPromise) return state.mcpPromise;
    state.mcpPromise = (async () => {
      const initialized = await mcpRequest("initialize", {
        protocolVersion: "2025-03-26",
        capabilities: {},
        clientInfo: { name: "twiggy-genie-web", version: "1.0.0" }
      });
      if (initialized && initialized.protocolVersion) {
        state.mcpProtocol = initialized.protocolVersion;
      }
      await mcpRequest("notifications/initialized", undefined, true);
      const listed = await mcpRequest("tools/list", {});
      const names = new Set((listed.tools || []).map((tool) => tool.name));
      const required = [
        "search_restaurants", "get_menu", "add_to_cart", "view_cart",
        "preview_order", "place_order", "track_order", "cancel_order"
      ];
      if (required.some((name) => !names.has(name))) {
        throw new Error("The MCP server is missing one or more commerce tools");
      }
      state.mcpReady = true;
      setConnection(true, "Commerce + MCP connected");
    })();
    try {
      await state.mcpPromise;
    } finally {
      state.mcpPromise = null;
    }
  }

  async function callTool(name, args = {}) {
    if (!state.mcpReady) await initializeMcp();
    addActivity(name);
    const result = await mcpRequest("tools/call", { name, arguments: args });
    if (result && result.isError) {
      const message = (result.content || []).map((item) => item.text).filter(Boolean).join(" ");
      throw new Error(message || `The ${name} tool failed`);
    }
    if (result && result.structuredContent) return result.structuredContent;
    for (const item of (result && result.content) || []) {
      if (item.type === "text") {
        try { return JSON.parse(item.text); } catch {}
      }
    }
    return result || {};
  }

  function setConnection(connected, message) {
    const status = $("#connection-status");
    status.classList.toggle("connected", connected);
    status.textContent = message;
    const dot = document.createElement("i");
    status.prepend(dot);
  }

  function addActivity(label) {
    state.activities.unshift(label);
    state.activities = state.activities.slice(0, 4);
    const list = $("#activity-list");
    list.replaceChildren();
    for (const activity of state.activities) {
      const item = document.createElement("span");
      item.className = "activity-item";
      item.textContent = activity.replaceAll("_", " ");
      list.append(item);
    }
  }

  function showToast(message, isError = false) {
    const toast = $("#toast");
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("show");
    window.clearTimeout(showToast.timeout);
    showToast.timeout = window.setTimeout(() => toast.classList.remove("show"), 3200);
  }

  function addMessage(text, kind) {
    const message = document.createElement("div");
    message.className = `message ${kind === "user" ? "user-message" : "genie-message"}`;
    const paragraph = document.createElement("p");
    paragraph.textContent = text;
    message.append(paragraph);
    $("#chat-feed").append(message);
    $("#chat-feed").scrollTop = $("#chat-feed").scrollHeight;
    return message;
  }

  async function streamAssistantReply(message, dishes, loadingMessage) {
    const paragraph = loadingMessage.querySelector("p");
    paragraph.textContent = "";
    try {
      const response = await fetch(`${apiUrl}/api/chat/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${state.token}`
        },
        body: JSON.stringify({
          message,
          recommendation_ids: dishes.map((dish) => dish.id)
        })
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || `AI request failed (${response.status})`);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let completed = false;
      while (!completed) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const blocks = buffer.split(/\r?\n\r?\n/);
        buffer = blocks.pop();
        for (const block of blocks) {
          const eventLine = block.split(/\r?\n/).find((line) => line.startsWith("event:"));
          const dataLine = block.split(/\r?\n/).find((line) => line.startsWith("data:"));
          if (!dataLine) continue;
          const data = dataLine.slice(5).trim();
          if (eventLine && eventLine.includes("error")) {
            throw new Error(JSON.parse(data).detail || "AI response failed");
          }
          if (data === "[DONE]") {
            completed = true;
            break;
          }
          const event = JSON.parse(data);
          paragraph.textContent += event.delta || "";
          $("#chat-feed").scrollTop = $("#chat-feed").scrollHeight;
        }
      }
      if (!paragraph.textContent) {
        paragraph.textContent = "I couldn't form a response just now. Your filtered menu picks are ready below.";
      }
    } catch (error) {
      paragraph.textContent = error.message.includes("OPENAI_API_KEY")
        ? "Your menu picks below are live and filtered. Streamed AI replies are not enabled yet; the server needs an OPENAI_API_KEY."
        : `Your live menu picks are ready, but Genie couldn't stream a reply: ${error.message}`;
    }
  }

  function setAuthMode(signup) {
    state.signup = signup;
    $("#signup-fields").classList.toggle("hidden", !signup);
    $("#auth-form").elements.password.autocomplete = signup ? "new-password" : "current-password";
    $("#auth-form").elements.password.minLength = signup ? 8 : 1;
    $("#auth-form").elements.password.required = true;
    $("#auth-submit").innerHTML = signup ? "Create account <span>→</span>" : "Sign in <span>→</span>";
    for (const [tab, active] of [
      [$("#login-tab"), !signup],
      [$("#signup-tab"), signup]
    ]) {
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    }
    $("#auth-error").textContent = "";
  }

  function showApp(profile) {
    state.profile = profile;
    $("#auth-view").classList.add("hidden");
    $("#app-view").classList.remove("hidden");
    $("#signout-button").classList.remove("hidden");
    $("#profile-summary").textContent =
      `${profile.city} · ${profile.diet} · Allergens: ${profile.allergens.length ? profile.allergens.join(", ") : "none listed"}`;
    initializeMcp().catch((error) => {
      state.mcpReady = false;
      setConnection(false, "MCP unavailable");
      showToast(`MCP connection: ${error.message}`, true);
    }).then(() => {
      refreshCart();
      loadPopular();
    });
  }

  async function onAuthSubmit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const button = $("#auth-submit");
    button.disabled = true;
    $("#auth-error").textContent = "";
    try {
      let result;
      if (state.signup) {
        const allergens = String(values.get("allergens") || "")
          .split(",").map((item) => item.trim()).filter(Boolean);
        result = await api("/api/auth/signup", {
          method: "POST",
          body: {
            email: values.get("email"),
            password: values.get("password"),
            profile: {
              city: values.get("city"),
              diet: values.get("diet"),
              allergens,
              budget: Number(values.get("budget"))
            }
          }
        });
      } else {
        result = await api("/api/auth/login", {
          method: "POST",
          body: { email: values.get("email"), password: values.get("password") }
        });
      }
      state.token = result.token;
      sessionStorage.setItem("twiggy_token", result.token);
      showApp(result.profile);
    } catch (error) {
      $("#auth-error").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  async function searchDishes(query = "") {
    const budgetMatch = query.match(/(?:under|below|max(?:imum)?|within)\s*(?:₹|rs\.?\s*)?([\d,]+)/i);
    const spiceMatch = query.match(/spicy|hot/i);
    const maxPrice = budgetMatch
      ? Number(budgetMatch[1].replaceAll(",", ""))
      : Number(state.profile.budget || 500);
    const params = new URLSearchParams({
      city: state.profile.city,
      diet: state.profile.diet,
      max_price: String(maxPrice),
      max_spice: spiceMatch ? "5" : (/mild|not spicy/i.test(query) ? "2" : "5")
    });
    for (const allergen of state.profile.allergens) {
      params.append("allergens", allergen);
    }
    const cuisineMatch = query.match(
      /\b(north indian|south indian|indian|chinese|italian|mexican|thai|continental|japanese|korean|bengali|punjabi)\b/i
    );
    const restaurants = await callTool("search_restaurants", {
      city: state.profile.city,
      cuisine: cuisineMatch ? cuisineMatch[1] : "",
      open_only: true
    });
    addActivity("search_dishes");
    const data = await api(`/search/dishes?${params.toString()}`);
    const term = query.toLowerCase();
    let dishes = data.dishes;
    if (cuisineMatch) {
      const restaurantIds = new Set(
        (restaurants.restaurants || []).map((restaurant) => restaurant.id)
      );
      dishes = dishes.filter((dish) => restaurantIds.has(dish.restaurant_id));
    }
    if (/dessert|sweet/i.test(term)) {
      dishes = dishes.filter((dish) => /dessert|sweet|cake|ice cream|gulab|halwa/i.test(dish.name));
    } else if (/biryani/i.test(term)) {
      dishes = dishes.filter((dish) => /biryani/i.test(dish.name));
    }
    dishes.sort((left, right) => right.rating - left.rating);
    if (dishes.length) {
      await callTool("get_menu", { restaurant_id: dishes[0].restaurant_id });
    }
    return { dishes: dishes.slice(0, 8), maxPrice };
  }

  function renderDishes(dishes) {
    const grid = $("#results-grid");
    grid.replaceChildren();
    $("#results-count").textContent = dishes.length ? `${dishes.length} picks` : "";
    if (!dishes.length) {
      const empty = document.createElement("div");
      empty.className = "empty-results";
      empty.textContent = "No matches for those filters. Try another dish, budget, or preference.";
      grid.append(empty);
      return;
    }
    for (const dish of dishes) {
      const card = document.createElement("article");
      card.className = "dish-card";
      const symbol = document.createElement("div");
      symbol.className = "dish-symbol";
      symbol.textContent = dish.veg_type === "nonveg" ? "🍲" : "🥗";
      const info = document.createElement("div");
      info.className = "dish-info";
      const title = document.createElement("h3");
      title.textContent = dish.name;
      const restaurant = document.createElement("p");
      restaurant.textContent = `${dish.restaurant_name} · ${dish.city}`;
      const meta = document.createElement("div");
      meta.className = "dish-meta";
      meta.textContent = `★ ${Number(dish.rating).toFixed(1)}  ·  ${dish.prep_minutes} min`;
      const bottom = document.createElement("div");
      bottom.className = "dish-bottom";
      const price = document.createElement("span");
      price.className = "dish-price";
      price.textContent = `₹${Number(dish.price).toFixed(0)}`;
      const add = document.createElement("button");
      add.className = "add-button";
      add.type = "button";
      add.textContent = "+";
      add.setAttribute("aria-label", `Add ${dish.name} to cart`);
      add.addEventListener("click", async () => {
        add.disabled = true;
        try {
          await callTool("add_to_cart", { dish_id: dish.id, quantity: 1 });
          await refreshCart();
          showToast(`${dish.name} added to your bag`);
        } catch (error) {
          showToast(error.message, true);
        } finally {
          add.disabled = false;
        }
      });
      bottom.append(price, add);
      info.append(title, restaurant, meta, bottom);
      card.append(symbol, info);
      grid.append(card);
    }
  }

  async function runSearch(query) {
    $("#results-title").textContent = query ? "Your picks" : "Popular near you";
    if (/^(something nice|make it two|make it \d+)$/i.test(query.trim())) {
      addMessage(
        "What dish or cuisine did you have in mind? I can narrow it down once I know a little more.",
        "genie"
      );
      return;
    }
    const loadingMessage = addMessage(query
      ? "Checking open restaurants and menu matches against your profile…"
      : "Here are a few well-rated picks that fit your profile.", "genie");
    try {
      const result = await searchDishes(query);
      renderDishes(result.dishes);
      if (!result.dishes.length) {
        loadingMessage.querySelector("p").textContent =
          "I couldn't find a matching dish. Try a wider budget or a different request.";
      } else {
        await streamAssistantReply(query, result.dishes, loadingMessage);
      }
    } catch (error) {
      loadingMessage.querySelector("p").textContent =
        `I couldn't load recommendations: ${error.message}`;
      showToast(error.message, true);
    }
  }

  async function loadPopular() {
    try {
      const result = await searchDishes("");
      renderDishes(result.dishes);
    } catch (error) {
      setConnection(false, "API unavailable");
      showToast(error.message, true);
    }
  }

  async function refreshCart() {
    try {
      const cart = await callTool("view_cart");
      renderCart(cart);
    } catch (error) {
      if (!state.mcpReady) {
        const cart = await api("/api/cart");
        renderCart(cart);
      } else {
        showToast(error.message, true);
      }
    }
  }

  function renderCart(cart) {
    const items = $("#cart-items");
    items.replaceChildren();
    $("#cart-count").textContent = cart.item_count || 0;
    $("#cart-total").textContent = `₹${Number(cart.total || 0).toFixed(2)}`;
    $("#cart-summary").classList.toggle("hidden", !cart.items.length);
    if (!cart.items.length) {
      const empty = document.createElement("div");
      empty.className = "empty-cart";
      const mark = document.createElement("span");
      mark.textContent = "✳";
      const text = document.createElement("p");
      text.textContent = "Your bag is waiting\nfor something delicious.";
      empty.append(mark, text);
      items.append(empty);
      return;
    }
    for (const item of cart.items) {
      const row = document.createElement("div");
      row.className = "cart-item";
      const name = document.createElement("strong");
      name.textContent = `${item.name} × ${item.quantity}`;
      const price = document.createElement("span");
      price.className = "cart-item-price";
      price.textContent = `₹${(item.price * item.quantity).toFixed(2)}`;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "remove-item";
      remove.textContent = "Remove";
      remove.addEventListener("click", async () => {
        try {
          await api(`/api/cart/items/${encodeURIComponent(item.dish_id)}`, { method: "DELETE" });
          await refreshCart();
          showToast("Item removed");
        } catch (error) { showToast(error.message, true); }
      });
      row.append(name, price, remove);
      items.append(row);
    }
  }

  function showOrderPreview(preview) {
    state.confirmation = preview.confirmation_id;
    const card = $("#order-card");
    card.replaceChildren();
    card.classList.remove("hidden");
    const title = document.createElement("h3");
    title.textContent = "Review your order";
    const details = document.createElement("p");
    details.textContent = `${preview.items.map((item) => `${item.name} × ${item.quantity}`).join(", ")} · Total ₹${Number(preview.total).toFixed(2)}`;
    const expiry = document.createElement("p");
    expiry.textContent = `Confirmation expires in ${preview.expires_in_minutes} minutes.`;
    const place = document.createElement("button");
    place.type = "button";
    place.className = "button button-primary";
    place.textContent = "Confirm & place order";
    place.addEventListener("click", placeOrder);
    const back = document.createElement("button");
    back.type = "button";
    back.className = "button button-quiet";
    back.textContent = "Not now";
    back.addEventListener("click", () => {
      state.confirmation = null;
      card.classList.add("hidden");
    });
    const actions = document.createElement("div");
    actions.className = "order-actions";
    actions.append(place, back);
    card.append(title, details, expiry, actions);
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function previewOrder() {
    try {
      let preview = await callTool("preview_order", { allow_over_2000: false });
      if (preview.requires_extra_confirmation) {
        const confirmed = window.confirm(
          `This order is ₹${Number(preview.total).toFixed(2)}, over ₹2,000. Continue to review it?`
        );
        if (!confirmed) return;
        preview = await callTool("preview_order", { allow_over_2000: true });
      }
      showOrderPreview(preview);
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function placeOrder() {
    if (!state.confirmation) return;
    const confirmed = window.confirm("Place this order now? This action can't be undone here.");
    if (!confirmed) return;
    try {
      const order = await callTool("place_order", {
        confirmation_id: state.confirmation,
        user_confirmed: true
      });
      state.confirmation = null;
      state.lastOrderId = order.order_id;
      $("#order-card").classList.add("hidden");
      await refreshCart();
      showOrder(order.order_id, order.status, "Your order is in.");
      showToast(`Order ${order.order_id} placed`);
    } catch (error) { showToast(error.message, true); }
  }

  function showOrder(orderId, status, message) {
    const card = $("#order-card");
    card.replaceChildren();
    card.classList.remove("hidden");
    const title = document.createElement("h3");
    title.textContent = message;
    const details = document.createElement("p");
    details.textContent = `Order ${orderId} · ${status.replaceAll("_", " ")}`;
    const actions = document.createElement("div");
    actions.className = "order-actions";
    const track = document.createElement("button");
    track.type = "button";
    track.className = "button button-primary";
    track.textContent = "Track order";
    track.addEventListener("click", async () => {
      try {
        const result = await callTool("track_order", { order_id: orderId });
        showOrder(orderId, result.status, "Order update");
      } catch (error) { showToast(error.message, true); }
    });
    actions.append(track);
    if (status === "PLACED" || status === "ACCEPTED") {
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "button button-quiet";
      cancel.textContent = "Cancel order";
      cancel.addEventListener("click", async () => {
        if (!window.confirm("Cancel this order?")) return;
        try {
          const result = await callTool("cancel_order", { order_id: orderId });
          showOrder(orderId, result.status, "Order cancelled");
        } catch (error) { showToast(error.message, true); }
      });
      actions.append(cancel);
    }
    card.append(title, details, actions);
  }

  async function boot() {
    $("#login-tab").addEventListener("click", () => setAuthMode(false));
    $("#signup-tab").addEventListener("click", () => setAuthMode(true));
    $("#auth-form").addEventListener("submit", onAuthSubmit);
    $("#chat-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const input = $("#chat-input");
      const query = input.value.trim();
      if (!query) return;
      input.value = "";
      addMessage(query, "user");
      runSearch(query);
    });
    document.querySelectorAll(".suggestion").forEach((button) => {
      button.addEventListener("click", () => {
        const query = button.textContent;
        addMessage(query, "user");
        runSearch(query);
      });
    });
    $("#preview-button").addEventListener("click", previewOrder);
    $("#signout-button").addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch (error) {
        showToast(`Session logout: ${error.message}`, true);
      }
      state.token = null;
      sessionStorage.removeItem("twiggy_token");
      window.location.reload();
    });
    try {
      const health = await fetch(`${apiUrl}/health`);
      if (health.ok) setConnection(true, "Commerce API ready");
      else setConnection(false, "API unavailable");
    } catch {
      setConnection(false, "API unavailable");
    }
    if (state.token) {
      try {
        const profile = await api("/api/profile");
        showApp(profile);
      } catch {
        state.token = null;
        sessionStorage.removeItem("twiggy_token");
      }
    }
    if (!state.token) $("#auth-view").classList.remove("hidden");
  }

  boot();
})();
