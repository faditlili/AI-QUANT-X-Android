package com.aiquantx.ui


import android.app.Activity
import android.content.ComponentCallbacks2
import android.content.res.Configuration
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.dp
import com.aiquantx.core.ModelId
import com.aiquantx.core.ModelDescriptor
import com.aiquantx.core.RuntimeResult
import com.aiquantx.modelmanager.ModelSessionController
import com.aiquantx.modelmanager.QwenRuntimeProvider
import com.aiquantx.diagnostics.DeviceResourcesReader
import com.aiquantx.diagnostics.LocalDiagnosticsLog
import com.aiquantx.modelmanager.ModelCatalog
import com.aiquantx.modelmanager.ModelMemoryPolicy
import com.aiquantx.network.NetworkMonitor
import com.aiquantx.network.NetworkState
import com.aiquantx.storage.ConversationEntity
import com.aiquantx.storage.ConversationRepository
import com.aiquantx.storage.MessageEntity
import com.aiquantx.storage.DatabaseFactory
import com.aiquantx.storage.SettingsStore
import com.aiquantx.backup.DatabaseBackupCoordinator
import com.aiquantx.storage.AppSettings
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

private data class AppPage(val title: String, val key: String)
private val pages = listOf(
    AppPage("الرئيسية", "home"), AppPage("محرك التداول", "engine"), AppPage("المساعد الذكي", "assistant"),
    AppPage("التخزين المحلي", "storage"),
    AppPage("حالة الشبكة", "network"), AppPage("موارد الجهاز", "resources"),
    AppPage("النسخ والاستعادة", "backup"), AppPage("السجلات والتشخيص", "logs"),
    AppPage("الإعدادات", "settings")
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppRoot(
    engineScreen: @Composable () -> Unit = {},
    onBeforeRestore: suspend () -> Unit = {},
    onAfterRestore: suspend () -> Unit = {},
    qwenWorkspaceOnly: Boolean = false,
    onCloseQwen: () -> Unit = {}
) {
    val context = LocalContext.current
    val database = remember { DatabaseFactory.get(context) }
    val repository = remember { ConversationRepository(database.conversationDao()) }
    val conversations by repository.observeConversations().collectAsState(initial = emptyList())
    val networkFlow = remember { NetworkMonitor(context).observe() }
    val network by networkFlow.collectAsState(initial = NetworkState(false, emptySet()))
    val resources = remember { DeviceResourcesReader(context) }
    val settingsStore = remember { SettingsStore(context) }
    val settings by settingsStore.settings.collectAsState(initial = AppSettings())
    val diagnostics = remember { LocalDiagnosticsLog(context) }
    val modelDirectory = remember { File(context.filesDir, "models").apply { mkdirs() } }
    val modelController = remember { QwenRuntimeProvider.initialize(context) }
    val modelSnapshot by modelController.state.collectAsState()
    val visiblePages = remember(qwenWorkspaceOnly) {
        if (qwenWorkspaceOnly) pages.filter { it.key == "assistant" } else pages
    }
    var selectedPage by remember(qwenWorkspaceOnly) { mutableStateOf(if (qwenWorkspaceOnly) "assistant" else "home") }
    var resourceSnapshot by remember { mutableStateOf(resources.read()) }
    var activeConversationId by remember { mutableStateOf<String?>(null) }
    val selectedModel = ModelId.QWEN_3_5_2B.name
    var contextTokens by remember(settings.contextTokens) { mutableIntStateOf(settings.contextTokens) }
    val scope = rememberCoroutineScope()
    val view = LocalView.current
    val diagnosticsEnabled by rememberUpdatedState(settings.diagnosticsEnabled)
    val bundledInstallStatus by QwenRuntimeProvider.installState.collectAsState()
    var autoLoadAttempted by remember { mutableStateOf(false) }
    var autoLoadMessage by remember { mutableStateOf("يتم تجهيز Qwen تلقائياً عند فتح المساعد.") }

    LaunchedEffect(qwenWorkspaceOnly, bundledInstallStatus) {
        val ready = bundledInstallStatus.startsWith("تم تثبيت نموذج Qwen") ||
            bundledInstallStatus.startsWith("نموذج Qwen المضمّن جاهز")
        if (qwenWorkspaceOnly && ready && !autoLoadAttempted) {
            autoLoadAttempted = true
            val modelFile = File(modelDirectory, ModelCatalog.QWEN_FILE_NAME)
            val availableRam = withContext(Dispatchers.IO) { resources.read().availableRamBytes }
            if (!modelFile.isFile || modelFile.length() != ModelCatalog.QWEN_SIZE_BYTES) {
                autoLoadMessage = "ملف Qwen المضمّن لم يكتمل تثبيته؛ أعد فتح المساعد بعد اكتمال التجهيز."
            } else if (ModelMemoryPolicy.isLowMemory(modelFile.length(), availableRam)) {
                autoLoadMessage = "تم تجهيز Qwen، لكن التحميل التلقائي تأجل لحماية ذاكرة الهاتف. أغلق التطبيقات الأخرى ثم أعد فتح المساعد."
            } else {
                autoLoadMessage = "جارٍ تحميل Qwen تلقائياً إلى الذاكرة…"
                autoLoadMessage = when (val result = loadModelSafely(modelController, ModelCatalog.qwen, contextTokens)) {
                    is RuntimeResult.Success -> "Qwen جاهز الآن. يعمل محلياً دون اختيار نموذج أو استيراد ملف."
                    is RuntimeResult.Failure -> "تعذر تحميل Qwen تلقائياً (${result.code}): ${result.message}"
                }
            }
        }
    }

    DisposableEffect(context.applicationContext, modelController) {
        val app = context.applicationContext
        val callbacks = object : ComponentCallbacks2 {
            override fun onTrimMemory(level: Int) {
                if (level >= ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW) {
                    modelController.cancelGeneration()
                    scope.launch { modelController.stop() }
                }
            }
            override fun onLowMemory() {
                modelController.cancelGeneration()
                scope.launch { modelController.stop() }
            }
            override fun onConfigurationChanged(newConfig: Configuration) = Unit
        }
        app.registerComponentCallbacks(callbacks)
        onDispose {
            app.unregisterComponentCallbacks(callbacks)
            modelController.cancelGeneration()
        }
    }

    // Apply the preference only while inference is active; always clear on disposal.
    DisposableEffect(view, settings.keepScreenOnDuringInference, modelSnapshot.state) {
        val shouldKeepOn = settings.keepScreenOnDuringInference &&
            modelSnapshot.state in setOf(com.aiquantx.core.ModelState.LOADING, com.aiquantx.core.ModelState.RUNNING)
        view.keepScreenOn = shouldKeepOn
        onDispose { view.keepScreenOn = false }
    }
    val backupCoordinator = remember { DatabaseBackupCoordinator(context) }
    var backupBusy by remember { mutableStateOf(false) }
    var backupStatus by remember { mutableStateOf<String?>(null) }
    val createBackupLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        if (uri != null) scope.launch {
            backupBusy = true
            backupStatus = null
            val temp = File(context.cacheDir, "aqx-export-${System.currentTimeMillis()}.zip")
            try {
                backupCoordinator.createBackup(temp)
                withContext(Dispatchers.IO) {
                    context.contentResolver.openOutputStream(uri, "w")?.use { output -> temp.inputStream().use { it.copyTo(output) } }
                        ?: error("تعذر فتح وجهة حفظ النسخة")
                }
                backupStatus = "اكتمل إنشاء النسخة والتحقق من قاعدة البيانات: ${temp.length()} بايت قبل التصدير."
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                backupStatus = "فشل النسخ الاحتياطي: ${failure.message ?: "خطأ غير معروف"}"
            } finally {
                temp.delete()
                backupBusy = false
            }
        }
    }
    val restoreBackupLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            backupBusy = true
            backupStatus = null
            val temp = File(context.cacheDir, "aqx-import-${System.currentTimeMillis()}.zip")
            try {
                withContext(Dispatchers.IO) {
                    context.contentResolver.openInputStream(uri)?.use { input -> temp.outputStream().use { input.copyTo(it) } }
                        ?: error("تعذر قراءة ملف النسخة")
                }
                val stopped = modelController.stop()
                if (stopped is RuntimeResult.Failure) error("تعذر إيقاف النموذج: ${stopped.message}")
                onBeforeRestore()
                backupCoordinator.restoreBackup(temp)
                onAfterRestore()
                backupStatus = "تم التحقق من النسخة واستعادة قاعدة البيانات والإعدادات والنماذج المضمنة. سيعاد تحميل واجهة التطبيق."
                (context as? Activity)?.recreate()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                backupStatus = "فشلت الاستعادة: ${failure.message ?: "خطأ غير معروف"}"
            } finally {
                temp.delete()
                backupBusy = false
            }
        }
    }

    LaunchedEffect(settings.diagnosticsEnabled) { if (settings.diagnosticsEnabled) diagnostics.record(LocalDiagnosticsLog.Level.INFO, "app", "application_ui_started") }
    LaunchedEffect(selectedPage) {
        if (selectedPage == "resources") {
            while (true) {
                resourceSnapshot = withContext(Dispatchers.IO) { resources.read() }
                kotlinx.coroutines.delay(5_000)
            }
        }
    }

    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Rtl) {
        Scaffold(
            topBar = {
                TopAppBar(
                    title = { Text("AI-QUANT-X Pro") },
                    actions = {
                        if (qwenWorkspaceOnly) TextButton(onClick = onCloseQwen) { Text("العودة إلى اللوحة") }
                    }
                )
            }
        ) { padding ->
            Column(Modifier.fillMaxSize().padding(padding)) {
                if (!qwenWorkspaceOnly) {
                    Row(
                        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        visiblePages.forEach { page ->
                            FilterChip(
                                selected = selectedPage == page.key,
                                onClick = { selectedPage = page.key },
                                label = { Text(page.title) }
                            )
                        }
                    }
                    HorizontalDivider()
                }
                Column(
                    Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    when (selectedPage) {
                        "engine" -> engineScreen()
                        "home" -> {
                            Text("لوحة التحكم", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("الذكاء الاصطناعي المحلي", "محرك استدلال C++ محلي عبر JNI. الرسائل لا تغادر الهاتف إلى خادم استدلال خارجي.")
                            InfoCard("النماذج", "Qwen3.5-2B هو النموذج المحلي الوحيد المعتمد. لا توجد نماذج بديلة أو خدمة استدلال خارجية.")
                            InfoCard("الاتصال", if (network?.connected == true) "متصل بالإنترنت عبر ${network?.transports?.joinToString().orEmpty()}" else "غير متصل أو جارٍ تحديد الحالة")
                            InfoCard("المحادثات المحفوظة", "${conversations.size} محادثة محفوظة محلياً")
                            InfoCard("محرك AI-QUANT-X الأصلي", "محرك Python مدمج داخل التطبيق. التداول محاكاة ورقية فقط؛ لا تُرسل أوامر حقيقية إلى Binance.")
                        }
                        "assistant" -> AssistantScreen(
                            conversations = conversations,
                            repository = repository,
                            activeConversationId = activeConversationId,
                            onConversationSelected = { activeConversationId = it },
                            selectedModel = selectedModel,
                            onModelSelected = {},
                            onNewConversation = { activeConversationId = null },
                            onManageModels = {},
                            modelController = modelController,
                            modelStateMessage = autoLoadMessage.ifBlank { modelSnapshot.message },
                            modelRunning = modelSnapshot.state == com.aiquantx.core.ModelState.RUNNING,
                            loadedModelId = modelSnapshot.modelId
                        )
                        "storage" -> {
                            Text("التخزين المحلي", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("قاعدة البيانات", "Room / SQLite · ${conversations.size} محادثة محفوظة")
                            InfoCard("مجلد النماذج", modelDirectory.absolutePath)
                            val files = modelDirectory.listFiles()?.filter { it.isFile }.orEmpty()
                            if (files.isEmpty()) InfoCard("ملفات النماذج", "لا توجد ملفات GGUF في المجلد الخاص بالتطبيق.")
                            files.forEach { InfoCard(it.name, "${formatBytes(it.length())} · ${if (it.canRead()) "قابل للقراءة" else "غير قابل للقراءة"}") }
                        }
                        "network" -> {
                            Text("حالة الشبكة", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("الاتصال", if (network?.connected == true) "متصل" else "غير متصل / غير معروف")
                            InfoCard("نوع الشبكة", network?.transports?.joinToString().takeUnless { it.isNullOrBlank() } ?: "لا توجد شبكة نشطة معروفة")
                            InfoCard("العمل دون إنترنت", "المحادثات المحلية والملفات المخزنة تبقى متاحة. المعلومات الحديثة تحتاج مصدراً خارجياً.")
                        }
                        "resources" -> {
                            val current = resourceSnapshot
                            Text("موارد الجهاز", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("الذاكرة المتاحة", formatBytes(current.availableRamBytes))
                            InfoCard("إجمالي الذاكرة", formatBytes(current.totalRamBytes))
                            InfoCard("التخزين المتاح", formatBytes(current.availableStorageBytes))
                            InfoCard("البطارية", current.batteryPercent?.let { "$it%" } ?: "غير متاح")
                            InfoCard("ضغط الذاكرة", if (current.ramPressure) "مرتفع — يفضّل إيقاف النموذج أو تجنب تحميله" else "ضمن الحدود الاسترشادية")
                            InfoCard("مساحة التخزين", if (current.storagePressure) "منخفضة — أقل من 1 GiB متاح" else "متاحة")
                            Text("تتحدث القراءات كل 5 ثوانٍ أثناء عرض هذه الشاشة فقط. لا يجري قياس حرارة المعالج أو استخدام CPU.", style = MaterialTheme.typography.bodySmall)
                        }
                        "backup" -> {
                            Text("النسخ الاحتياطي والاستعادة", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("المحتوى", "نسخة ZIP تتضمن قاعدة المحادثات، وقاعدة محرك التداول الورقي عند وجودها، ومجموعة ملفات GGUF المثبتة، وإعدادات التطبيق، مع Manifest وبصمات SHA-256.")
                            Button(onClick = { createBackupLauncher.launch("AI-QUANT-X-backup-${System.currentTimeMillis()}.zip") }, enabled = !backupBusy) {
                                Text(if (backupBusy) "جارٍ تنفيذ العملية…" else "إنشاء نسخة احتياطية")
                            }
                            OutlinedButton(onClick = { restoreBackupLauncher.launch(arrayOf("application/zip", "application/octet-stream")) }, enabled = !backupBusy) {
                                Text("استعادة نسخة ZIP")
                            }
                            backupStatus?.let { InfoCard("نتيجة العملية", it) }
                            InfoCard("تحذير الاستعادة", "الاستعادة تستبدل قاعدة المحادثات ومجموعة ملفات GGUF والإعدادات الموجودة في النسخة. قاعدة محرك التداول تُستعاد إذا كانت موجودة داخل الأرشيف؛ إن لم تكن موجودة يُحتفظ بالقاعدة الحالية. اختر ملفاً موثوقاً ولا تغلق التطبيق أثناء العملية؛ يتم إيقاف النموذج والمحرك قبل الاستعادة.")
                            InfoCard("حدود النسخة", "لا تتضمن السجلات التشخيصية أو أسرار التوقيع. تُستعاد إعدادات التطبيق وملفات GGUF عند وجودها في النسخة. بصمات SHA-256 تكشف التلف العرضي ولا تثبت هوية ناشر النسخة.")
                        }
                        "logs" -> {
                            Text("السجلات والتشخيص", style = MaterialTheme.typography.headlineMedium)
                            InfoCard("حالة التطبيق", "سجل محلي محدود الحجم داخل مساحة التطبيق الخاصة. لا تُسجل نصوص المحادثات أو كلمات المرور.")
                            InfoCard("حالة المحرك", "مصدر JNI ومحرك llama.cpp مثبت الإصدار أُضيفا؛ بناء NDK والتحقق من التشغيل لم ينفذا بعد.")
                            Text(diagnostics.readRecent(), style = MaterialTheme.typography.bodySmall)
                            OutlinedButton(onClick = { diagnostics.clear(); if (settings.diagnosticsEnabled) diagnostics.record(LocalDiagnosticsLog.Level.INFO, "diagnostics", "log_cleared") }) { Text("مسح السجل المحلي") }
                        }
                        "settings" -> {
                            Text("الإعدادات", style = MaterialTheme.typography.headlineMedium)
                            Text("حجم السياق الافتراضي: $contextTokens رمز")
                            Slider(value = contextTokens.toFloat(), onValueChange = { contextTokens = it.toInt() }, valueRange = 512f..2048f, steps = 5)
                            Button(onClick = { scope.launch { settingsStore.setContextTokens(contextTokens); if (settings.diagnosticsEnabled) diagnostics.record(LocalDiagnosticsLog.Level.INFO, "settings", "context_tokens_updated") } }) { Text("حفظ الإعدادات") }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("تفعيل السجلات التشخيصية"); Switch(checked = settings.diagnosticsEnabled, onCheckedChange = { enabled -> scope.launch { settingsStore.setDiagnosticsEnabled(enabled) } }) }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("إبقاء الشاشة مضاءة أثناء الاستدلال"); Switch(checked = settings.keepScreenOnDuringInference, onCheckedChange = { enabled -> scope.launch { settingsStore.setKeepScreenOnDuringInference(enabled) } }) }
                            Text("الإعدادات تحفظ محلياً باستخدام DataStore.", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AssistantScreen(
    conversations: List<ConversationEntity>,
    repository: ConversationRepository,
    activeConversationId: String?,
    onConversationSelected: (String) -> Unit,
    selectedModel: String,
    onModelSelected: (String) -> Unit,
    onNewConversation: () -> Unit,
    onManageModels: () -> Unit,
    modelController: ModelSessionController,
    modelStateMessage: String?,
    modelRunning: Boolean,
    loadedModelId: ModelId?
) {
    val scope = rememberCoroutineScope()
    var prompt by remember { mutableStateOf("") }
    var sending by remember { mutableStateOf(false) }
    var inferenceMessage by remember { mutableStateOf<String?>(null) }
    val messageFlow = remember(activeConversationId) {
        activeConversationId?.let(repository::observeMessages) ?: flowOf(emptyList<MessageEntity>())
    }
    val messages by messageFlow.collectAsState(initial = emptyList())

    Text("المساعد الذكي", style = MaterialTheme.typography.headlineMedium)
    Card(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().padding(12.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Text(
                if (modelRunning) "●" else "○",
                color = if (modelRunning) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.secondary,
                style = MaterialTheme.typography.titleMedium
            )
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(if (modelRunning) "Qwen جاهز محلياً" else "حالة Qwen المحلي", style = MaterialTheme.typography.titleSmall)
                Text(
                    modelStateMessage ?: if (modelRunning) "Qwen جاهز للمحادثة" else "جارٍ تجهيز المساعد المحلي تلقائياً…",
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }
    }
    inferenceMessage?.let { InfoCard("نتيجة العملية", it) }
    Text("المحادثات السابقة", style = MaterialTheme.typography.titleMedium)
    if (conversations.isEmpty()) Text("لا توجد محادثات محفوظة بعد.")
    conversations.take(8).forEach { conversation ->
        TextButton(onClick = { onConversationSelected(conversation.id) }, modifier = Modifier.fillMaxWidth()) {
            Text(if (conversation.id == activeConversationId) "● ${conversation.title}" else conversation.title)
        }
    }
    OutlinedButton(onClick = onNewConversation) { Text("محادثة جديدة") }
    if (activeConversationId != null) {
        Text("الرسائل المحفوظة", style = MaterialTheme.typography.titleMedium)
        messages.forEach { message ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp)) {
                    Text(if (message.role == "user") "أنت" else if (message.role == "assistant") "المساعد" else "النظام", style = MaterialTheme.typography.labelMedium)
                    Text(message.content)
                }
            }
        }
    }
    OutlinedTextField(
        value = prompt, onValueChange = { prompt = it }, label = { Text("اكتب رسالتك للمساعد المحلي") },
        modifier = Modifier.fillMaxWidth(), minLines = 2
    )
    Button(
        onClick = {
            val text = prompt.trim()
            if (text.isNotEmpty() && !sending) {
                scope.launch {
                    sending = true
                    inferenceMessage = null
                    try {
                        val existingId = activeConversationId
                        val conversationId = if (existingId == null) {
                            repository.create(selectedModel, text).also(onConversationSelected)
                        } else {
                            repository.append(existingId, "user", text)
                            existingId
                        }
                        prompt = ""
                        val requestedModelId = runCatching { ModelId.valueOf(selectedModel) }.getOrNull()
                        if (requestedModelId == null || loadedModelId != requestedModelId) {
                            inferenceMessage = "النموذج المختار لا يطابق النموذج المحمّل حالياً. افتح إدارة النماذج وحمّل النموذج المطلوب أولاً. تم حفظ رسالة المستخدم محلياً."
                        } else {
                            val history = messages.takeLast(8).joinToString("\n") { message ->
                                val role = if (message.role == "assistant") "المساعد" else "المستخدم"
                                "$role: ${message.content}"
                            }
                            val contextualPrompt = buildString {
                                if (history.isNotBlank()) append("سياق المحادثة السابقة:\n").append(history).append("\n\n")
                                append("رسالة المستخدم الحالية:\n").append(text)
                            }
                            when (val result = modelController.generate(contextualPrompt, 256)) {
                                is RuntimeResult.Success -> repository.append(conversationId, "assistant", result.text)
                                is RuntimeResult.Failure -> inferenceMessage = "تعذر إنشاء إجابة محلية (${result.code}): ${result.message}. تم حفظ رسالة المستخدم محلياً."
                            }
                        }
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (error: Exception) {
                        inferenceMessage = "حدث خطأ أثناء حفظ الرسالة أو تشغيل النموذج: ${error.message ?: "خطأ غير معروف"}"
                    } finally {
                        sending = false
                    }
                }
            }
        }, enabled = prompt.isNotBlank() && !sending, modifier = Modifier.fillMaxWidth()
    ) { Text(if (sending) "جارٍ الاستدلال محلياً…" else "إرسال إلى النموذج المحلي") }
    if (sending) LinearProgressIndicator(Modifier.fillMaxWidth())
    InfoCard("الخصوصية", "تُرسل الرسالة إلى محرك GGUF المحلي داخل التطبيق فقط. لا يوجد اتصال بخادم استدلال خارجي.")
    InfoCard("سياق المحادثة", "تُرفق آخر ثماني رسائل محفوظة بالسؤال الحالي لتوفير سياق محادثة محدود. راجع طول السياق في الإعدادات.")
}


private suspend fun loadModelSafely(
    controller: ModelSessionController,
    descriptor: ModelDescriptor,
    contextTokens: Int
): RuntimeResult = try {
    controller.load(descriptor, contextTokens)
} catch (cancelled: CancellationException) {
    throw cancelled
} catch (failure: Exception) {
    RuntimeResult.Failure("LOAD_EXCEPTION", failure.message ?: "تعذر تحميل النموذج")
}

@Composable
private fun InfoCard(title: String, body: String) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(6.dp))
            Text(body)
        }
    }
}

private fun formatBytes(bytes: Long): String {
    if (bytes < 1024) return "$bytes B"
    val units = listOf("KB", "MB", "GB", "TB")
    var value = bytes.toDouble()
    var unit = -1
    do { value /= 1024.0; unit++ } while (value >= 1024.0 && unit < units.lastIndex)
    return "%.1f %s".format(value, units[unit])
}
