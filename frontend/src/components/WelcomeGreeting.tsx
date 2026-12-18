"use client";

import { useEffect, useState } from "react";

type WelcomeRole = "Admin" | "Examiner" | "Student";
const WELCOME_EMOJIS = ["👋", "🌟", "😊", "🎯", "✨", "🚀"];

interface WelcomeGreetingProps {
  role: WelcomeRole;
  name: string;
}

export default function WelcomeGreeting({ role, name }: WelcomeGreetingProps) {
  const [emoji, setEmoji] = useState("👋");

  useEffect(() => {
    setEmoji(WELCOME_EMOJIS[Math.floor(Math.random() * WELCOME_EMOJIS.length)]);
  }, []);

  return <p className="eg-workspace-subtitle text-white" style={{ color: "#ffffff" }} aria-live="polite">{emoji} Welcome, {role} {name}!</p>;
}
