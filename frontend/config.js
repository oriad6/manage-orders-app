// true = fake data in the browser, false = the real AWS account
const USE_MOCK = true;

const CONFIGS = {
  main: {
    REGION: "us-east-1",
    API_URL: "https://xxxx.execute-api.us-east-1.amazonaws.com/prod",
    USER_POOL_ID: "us-east-1_xxxx",
    CLIENT_ID: "xxxx"
  },
  backup: {
    REGION: "us-east-1",
    API_URL: "https://yyyy.execute-api.us-east-1.amazonaws.com/prod",
    USER_POOL_ID: "us-east-1_yyyy",
    CLIENT_ID: "yyyy"
  }
};
const env = new URLSearchParams(window.location.search).get("env");
const CONFIG = env === "backup" ? CONFIGS.backup : CONFIGS.main;
