# AlgoSphere — Web & Mobile App Deployment Guide

AlgoSphere is architected as a unified responsive WebApp + Mobile App:
1. **Responsive Web Terminal:** Optimized for multi-monitor and desktop trading workstations.
2. **Progressive Web App (PWA):** Instantly installable on iOS (Safari "Add to Home Screen") and Android (Chrome "Install App") with standalone window, safe-area-inset padding, and touch-optimized bottom navigation.
3. **Capacitor Native App:** Package the Next.js bundle into native Android APK / AAB and iOS Xcode project using Capacitor.

---

## 1. Mobile-First Features Implemented
- **Mobile Bottom Navigation Bar (`MobileBottomNav.tsx`):** Fixed bottom navigation bar active on mobile viewports (<768px), providing thumb-friendly access to Terminal, Strategies, Backtest, Portfolio, and Analytics.
- **PWA Manifest (`manifest.json`):** Configured with `display: "standalone"` and dark background `#0B0E14`.
- **Viewport Safe Insets:** Handled via `viewportFit: 'cover'` and `env(safe-area-inset-bottom)` to support modern iPhones with notch / dynamic island.
- **Touch-Friendly TradingView Charts:** Lightweight Charts supports pinch-to-zoom, pan, and crosshair gestures natively on mobile screens.

---

## 2. Running as a Native Mobile App via Capacitor

### Prerequisites
- Android Studio (for Android builds)
- Xcode (for macOS / iOS builds)
- Node.js & npm

### Build & Sync Steps

1. **Export the static frontend:**
   ```bash
   cd frontend
   npm run build
   ```

2. **Add Android / iOS Platforms (if not already added):**
   ```bash
   npm install @capacitor/android @capacitor/ios
   npx cap add android
   npx cap add ios
   ```

3. **Sync Web Assets to Native Project:**
   ```bash
   npx cap sync
   ```

4. **Launch Native Android App in Android Studio:**
   ```bash
   npx cap open android
   ```

5. **Launch Native iOS App in Xcode:**
   ```bash
   npx cap open ios
   ```

---

## 3. PWA Installation on Smartphones
- **iOS:** Open Safari -> Navigate to `https://<your-domain>` -> Tap "Share" -> Tap "Add to Home Screen".
- **Android:** Open Chrome -> Navigate to `https://<your-domain>` -> Tap menu -> Tap "Install app".
