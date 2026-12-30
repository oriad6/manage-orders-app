const CONFIGS = {
  main: {
    REGION: "us-east-1",
    API_URL: "https://3biaeuarlh.execute-api.us-east-1.amazonaws.com/prod",
    USER_POOL_ID: "us-east-1_iVBWOjaHa",
    CLIENT_ID: "3cs1qrmk1uep1j0o7ns7umng2o"
  },
  backup: {
    REGION: "us-east-1",
    API_URL: "https://vjh00h0mlb.execute-api.us-east-1.amazonaws.com/prod",
    USER_POOL_ID: "us-east-1_d3twp2ArU",
    CLIENT_ID: "pqrlefebifn03sv9gd4jsdqug"
  }
};
const env = new URLSearchParams(window.location.search).get("env");
const CONFIG = env === "backup" ? CONFIGS.backup : CONFIGS.main;

// While the details of an account are missing, the website shows fake data instead
const USE_MOCK = CONFIG.API_URL.includes("xxxx");
