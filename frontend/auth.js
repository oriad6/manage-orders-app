// Sign-up and sign-in with Amazon Cognito, used when USE_MOCK is false.
// The library works with callbacks, so each call is wrapped in a Promise.
function cognitoPool() {
  return new AmazonCognitoIdentity.CognitoUserPool({
    UserPoolId: CONFIG.USER_POOL_ID,
    ClientId: CONFIG.CLIENT_ID
  });
}

function cognitoUser(email) {
  return new AmazonCognitoIdentity.CognitoUser({ Username: email, Pool: cognitoPool() });
}

// Returns the current session. The library renews an expired token by itself
function cognitoSession() {
  return new Promise((resolve, reject) => {
    const user = cognitoPool().getCurrentUser();
    if (!user) {
      reject(new Error("Not signed in"));
      return;
    }
    user.getSession((error, session) => error ? reject(error) : resolve(session));
  });
}

const realAuth = {
  signUp(email, password) {
    const attributes = [
      new AmazonCognitoIdentity.CognitoUserAttribute({ Name: "email", Value: email })
    ];
    return new Promise((resolve, reject) => {
      cognitoPool().signUp(email, password, attributes, null, error => error ? reject(error) : resolve());
    });
  },

  confirm(email, code) {
    return new Promise((resolve, reject) => {
      cognitoUser(email).confirmRegistration(code, true, error => error ? reject(error) : resolve());
    });
  },

  resendCode(email) {
    return new Promise((resolve, reject) => {
      cognitoUser(email).resendConfirmationCode(error => error ? reject(error) : resolve());
    });
  },

  signIn(email, password) {
    const details = new AmazonCognitoIdentity.AuthenticationDetails({ Username: email, Password: password });
    return new Promise((resolve, reject) => {
      cognitoUser(email).authenticateUser(details, { onSuccess: () => resolve(), onFailure: reject });
    });
  },

  // After a page refresh: the email of the signed-in user, or null
  async restore() {
    try {
      const session = await cognitoSession();
      return session.getIdToken().payload.email;
    } catch (error) {
      return null;
    }
  },

  async getToken() {
    const session = await cognitoSession();
    return session.getIdToken().getJwtToken();
  },

  signOut() {
    const user = cognitoPool().getCurrentUser();
    if (user) user.signOut();
  }
};
