package app.squadsync.android

import android.app.Application

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        AppSettings.applyTheme(this)   // saved light/dark choice, before any screen is drawn
    }
}
