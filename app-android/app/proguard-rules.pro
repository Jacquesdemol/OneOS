# OneOS Release R8 / ProGuard keep rules

# One UI Design 0.9.13+oneui8's ImmersiveScrollHelper references SeslImmersiveScrollBehavior,
# which the pinned SESL Material (1.14.0+1.0.47-sesl9) does not ship.
-dontwarn com.google.android.material.appbar.SeslImmersiveScrollBehavior

# One UI Design's optional QR/barcode scanner (dev.oneuiproject.oneui.qr.**) is unused
# and its ML Kit / GMS dependencies are excluded in app/build.gradle.kts.
-dontwarn com.google.android.gms.tasks.**
-dontwarn com.google.mlkit.**

# smali-dexlib2 (used read-only by :core:safety HostInstalldTable) pulls optional
# Guava/JSR-305/errorprone annotations not shipped on Android runtime.
-dontwarn com.google.common.**
-dontwarn javax.annotation.**
-dontwarn org.checkerframework.**
-dontwarn com.google.errorprone.**
-dontwarn com.google.j2objc.**

# Keep custom Views, Layouts, and Fragments inflated by XML class names or reflections.
-keepclassmembers class * extends android.view.View {
    public <init>(android.content.Context);
    public <init>(android.content.Context, android.util.AttributeSet);
    public <init>(android.content.Context, android.util.AttributeSet, int);
}
-keepclassmembers class * extends android.view.ViewGroup {
    public <init>(android.content.Context);
    public <init>(android.content.Context, android.util.AttributeSet);
    public <init>(android.content.Context, android.util.AttributeSet, int);
}
-keep class com.fahadali.oneos.ui.*View { *; }
-keep class com.fahadali.oneos.ui.*Layout { *; }
-keep class com.fahadali.oneos.ui.LoadingSpinner { *; }
-keep class * extends androidx.fragment.app.Fragment {
    public <init>();
}
-keep class * extends androidx.preference.PreferenceFragmentCompat {
    public <init>();
}
-keep class * extends androidx.recyclerview.widget.RecyclerView$ViewHolder { *; }

# Keep One UI Design & SESL widgets and Samsung internal reflection helpers.
-keep class androidx.reflect.** { *; }
-keep class dev.oneuiproject.oneui.** { *; }
-keep class androidx.appcompat.widget.Sesl* { *; }
-keep class androidx.appcompat.widget.Toolbar { *; }
-keep class androidx.core.content.FileProvider { *; }

# Keep XML menu/preference/onClick attributes and Parcelable/Serializable/JNI contracts.
-keepclassmembers class * extends android.os.Parcelable {
    public static final android.os.Parcelable$Creator CREATOR;
}
-keepclassmembers class * implements java.io.Serializable {
    static final long serialVersionUID;
    private static final java.io.ObjectStreamField[] serialPersistentFields;
    private void writeObject(java.io.ObjectOutputStream);
    private void readObject(java.io.ObjectInputStream);
    java.lang.Object writeReplace();
    java.lang.Object readResolve();
}
-keepclasseswithmembernames,includedescriptorclasses class * {
    native <methods>;
}
-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod
-keep @androidx.annotation.Keep class * { *; }
-keepclassmembers class * {
    @androidx.annotation.Keep *;
}

# Preserve OneOS Application, Activity, Service, Receiver, and explicit BuildConfig lookups.
-keep class com.fahadali.oneos.BuildConfig { *; }
-keep class com.fahadali.oneos.ui.OneOsApplication { *; }
-keep class com.fahadali.oneos.core.device.PropReader { *; }
-keep class com.fahadali.oneos.report.ReportSender { *; }
