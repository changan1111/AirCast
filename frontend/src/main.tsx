import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { AuthProvider } from "./auth";
import { TourProvider } from "./components/Tour";
import { FeedbackProvider } from "./components/Feedback";
import "./styles.css";
import "./theme.css";
import "./modern.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <FeedbackProvider><TourProvider><App /></TourProvider></FeedbackProvider>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>
);
