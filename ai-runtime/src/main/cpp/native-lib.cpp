#include <jni.h>
#include <android/log.h>
#include <llama.h>
#include "chat.h"

#include <algorithm>
#include <atomic>
#include <climits>
#include <cmath>
#include <mutex>
#include <string>
#include <vector>
#include <cstdint>

#define AQX_LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "AQX-Qwen", __VA_ARGS__)

namespace {
std::mutex g_mutex;
llama_model * g_model = nullptr;
llama_context * g_context = nullptr;
const llama_vocab * g_vocab = nullptr;
std::string g_model_id;
std::once_flag g_backend_once;
std::atomic<bool> g_cancel_requested{false};
common_chat_templates_ptr g_chat_templates;
constexpr const char * kCancelled = "__AQX_NATIVE_CANCELLED__";

void unloadLocked() {
    g_cancel_requested.store(false, std::memory_order_relaxed);
    g_chat_templates.reset();
    if (g_context) {
        llama_free(g_context);
        g_context = nullptr;
    }
    g_vocab = nullptr;
    g_model_id.clear();
    if (g_model) {
        llama_model_free(g_model);
        g_model = nullptr;
    }
}

void appendUtf8(std::string & out, uint32_t cp) {
    if (cp <= 0x7f) out.push_back(static_cast<char>(cp));
    else if (cp <= 0x7ff) {
        out.push_back(static_cast<char>(0xc0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else if (cp <= 0xffff) {
        out.push_back(static_cast<char>(0xe0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else {
        out.push_back(static_cast<char>(0xf0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    }
}

std::string fromJavaString(JNIEnv * env, jstring value) {
    if (!value) return {};
    const jchar * chars = env->GetStringChars(value, nullptr);
    if (!chars) return {};
    const jsize length = env->GetStringLength(value);
    std::string out;
    out.reserve(static_cast<size_t>(length) * 3U);
    for (jsize i = 0; i < length; ++i) {
        uint32_t cp = chars[i];
        if (cp >= 0xd800 && cp <= 0xdbff && i + 1 < length) {
            const uint32_t low = chars[i + 1];
            if (low >= 0xdc00 && low <= 0xdfff) {
                cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
                ++i;
            } else cp = 0xfffd;
        } else if (cp >= 0xdc00 && cp <= 0xdfff) cp = 0xfffd;
        appendUtf8(out, cp);
    }
    env->ReleaseStringChars(value, chars);
    return out;
}

jstring makeString(JNIEnv * env, const std::string & value) {
    std::vector<jchar> utf16;
    utf16.reserve(value.size());
    size_t i = 0;
    while (i < value.size()) {
        const uint8_t first = static_cast<uint8_t>(value[i++]);
        uint32_t cp = 0xfffd;
        size_t extra = 0;
        if (first <= 0x7f) { cp = first; extra = 0; }
        else if ((first & 0xe0) == 0xc0) { cp = first & 0x1f; extra = 1; }
        else if ((first & 0xf0) == 0xe0) { cp = first & 0x0f; extra = 2; }
        else if ((first & 0xf8) == 0xf0) { cp = first & 0x07; extra = 3; }
        bool valid = i + extra <= value.size();
        for (size_t j = 0; valid && j < extra; ++j) {
            const uint8_t next = static_cast<uint8_t>(value[i++]);
            if ((next & 0xc0) != 0x80) valid = false;
            else cp = (cp << 6) | (next & 0x3f);
        }
        if (!valid || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) cp = 0xfffd;
        if (cp <= 0xffff) utf16.push_back(static_cast<jchar>(cp));
        else {
            cp -= 0x10000;
            utf16.push_back(static_cast<jchar>(0xd800 + (cp >> 10)));
            utf16.push_back(static_cast<jchar>(0xdc00 + (cp & 0x3ff)));
        }
    }
    static const jchar empty = 0;
    return env->NewString(utf16.empty() ? &empty : utf16.data(), static_cast<jsize>(utf16.size()));
}

void throwIllegalState(JNIEnv * env, const char * message) {
    jclass cls = env->FindClass("java/lang/IllegalStateException");
    if (cls) env->ThrowNew(cls, message);
}

bool tokenizeText(const std::string & text, bool parseSpecial, std::vector<llama_token> & tokens) {
    if (text.empty()) return true;
    if (text.size() > static_cast<size_t>(INT_MAX)) return false;
    const int32_t needed = llama_tokenize(
        g_vocab, text.c_str(), static_cast<int32_t>(text.size()), nullptr, 0, false, parseSpecial);
    if (needed == INT32_MIN || needed == 0) return false;
    std::vector<llama_token> part(static_cast<size_t>(needed < 0 ? -needed : needed));
    const int32_t count = llama_tokenize(
        g_vocab, text.c_str(), static_cast<int32_t>(text.size()),
        part.data(), static_cast<int32_t>(part.size()), false, parseSpecial);
    if (count < 0) return false;
    part.resize(static_cast<size_t>(count));
    tokens.insert(tokens.end(), part.begin(), part.end());
    return true;
}

bool tokenizePrompt(const common_chat_prompt & prompt, std::vector<llama_token> & tokens) {
    for (const auto & part : prompt.parts) {
        if (!tokenizeText(part.text, !part.is_input(), tokens)) return false;
    }
    return !tokens.empty();
}

bool appendTokenPiece(llama_token token, std::string & output) {
    std::vector<char> buffer(256);
    int32_t count = llama_token_to_piece(g_vocab, token, buffer.data(),
                                         static_cast<int32_t>(buffer.size()), 0, false);
    if (count < 0) {
        if (count == INT32_MIN) return false;
        buffer.resize(static_cast<size_t>(-count));
        count = llama_token_to_piece(g_vocab, token, buffer.data(),
                                     static_cast<int32_t>(buffer.size()), 0, false);
    }
    if (count < 0) return false;
    output.append(buffer.data(), static_cast<size_t>(count));
    return true;
}

bool formatUserPrompt(const std::string & userText, common_chat_prompt & formatted) {
    if (!g_chat_templates) return false;
    const std::string system =
        "أنت مساعد AI-QUANT-X محلي. أجب بوضوح وباللغة التي يستخدمها المستخدم. "
        "قدّم إجابة موجزة وعملية، ولا تدّعِ الوصول إلى الإنترنت أو بيانات حديثة غير متاحة. "
        "أنت مستشار فقط؛ لا تنفذ صفقات ولا تتجاوز قواعد إدارة المخاطر.";

    common_chat_templates_inputs inputs;
    common_chat_msg systemMessage;
    systemMessage.role = "system";
    systemMessage.content = system;
    common_chat_msg userMessage;
    userMessage.role = "user";
    userMessage.content = userText;
    inputs.messages = {std::move(systemMessage), std::move(userMessage)};
    inputs.use_jinja = true;
    inputs.enable_thinking = false;
    inputs.add_generation_prompt = true;
    const common_chat_params rendered = common_chat_templates_apply(g_chat_templates.get(), inputs);
    formatted = rendered.prompt;
    return !formatted.parts.empty();
}

} // namespace

extern "C" JNIEXPORT jstring JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeRuntimeVersion(JNIEnv * env, jobject) {
    return makeString(env, std::string("llama.cpp ") + llama_version() + " / CPU backend");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeLoadModel(
    JNIEnv * env, jobject, jstring modelPath, jstring modelId, jint contextTokens, jint threads) {
    if (!modelPath) return makeString(env, "MODEL_PATH_EMPTY");
    if (!modelId) return makeString(env, "MODEL_ID_EMPTY");
    if (contextTokens < 512 || contextTokens > 2048) return makeString(env, "CONTEXT_OUT_OF_RANGE");
    if (threads < 1 || threads > 4) return makeString(env, "THREAD_COUNT_OUT_OF_RANGE");

    const std::string path = fromJavaString(env, modelPath);
    const std::string modelIdentifier = fromJavaString(env, modelId);
    if (path.empty()) return makeString(env, "MODEL_PATH_UNAVAILABLE");
    if (modelIdentifier != "QWEN_3_5_2B") {
        return makeString(env, "MODEL_ID_UNSUPPORTED");
    }

    std::lock_guard<std::mutex> lock(g_mutex);
    unloadLocked();
    std::call_once(g_backend_once, [] { llama_backend_init(); });

    llama_model_params modelParams = llama_model_default_params();
    modelParams.n_gpu_layers = 0;
    modelParams.load_mode = LLAMA_LOAD_MODE_MMAP;
    g_cancel_requested.store(false, std::memory_order_relaxed);
    g_model = llama_model_load_from_file(path.c_str(), modelParams);
    if (!g_model) {
        AQX_LOGE("llama_model_load_from_file failed");
        return makeString(env, "GGUF_LOAD_FAILED");
    }

    g_model_id = modelIdentifier;
    llama_context_params contextParams = llama_context_default_params();
    contextParams.n_ctx = static_cast<uint32_t>(contextTokens);
    contextParams.n_batch = std::min<uint32_t>(static_cast<uint32_t>(contextTokens), 256U);
    contextParams.n_ubatch = std::min<uint32_t>(contextParams.n_batch, 128U);
    contextParams.n_threads = threads;
    contextParams.n_threads_batch = threads;
    contextParams.n_seq_max = 1;
    g_context = llama_init_from_model(g_model, contextParams);
    if (!g_context) {
        unloadLocked();
        return makeString(env, "CONTEXT_INIT_FAILED");
    }
    g_vocab = llama_model_get_vocab(g_model);
    if (!g_vocab) {
        unloadLocked();
        return makeString(env, "MODEL_VOCAB_MISSING");
    }
    try {
        g_chat_templates = common_chat_templates_init(g_model, "");
    } catch (const std::exception & error) {
        AQX_LOGE("Qwen GGUF Jinja template initialization failed: %s", error.what());
        unloadLocked();
        return makeString(env, "CHAT_TEMPLATE_INIT_FAILED");
    }
    if (!g_chat_templates) {
        unloadLocked();
        return makeString(env, "CHAT_TEMPLATE_MISSING");
    }
    if (!common_chat_templates_was_explicit(g_chat_templates.get())) {
        unloadLocked();
        return makeString(env, "CHAT_TEMPLATE_NOT_EMBEDDED");
    }
    if (!common_chat_templates_support_enable_thinking(g_chat_templates.get())) {
        unloadLocked();
        return makeString(env, "CHAT_TEMPLATE_THINKING_CONTROL_UNSUPPORTED");
    }
    return makeString(env, "");
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeGenerate(
    JNIEnv * env, jobject, jstring prompt, jint maxTokens, jfloat temperature) {
    if (!prompt) {
        throwIllegalState(env, "Prompt is null");
        return nullptr;
    }
    if (maxTokens < 1 || maxTokens > 256) {
        throwIllegalState(env, "maxTokens must be between 1 and 256");
        return nullptr;
    }
    if (!std::isfinite(temperature) || temperature < 0.05f || temperature > 2.0f) {
        throwIllegalState(env, "temperature must be finite and between 0.05 and 2.0");
        return nullptr;
    }
    const std::string userText = fromJavaString(env, prompt);

    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_model || !g_context || !g_vocab) {
        throwIllegalState(env, "No model is loaded");
        return nullptr;
    }

    if (g_cancel_requested.load(std::memory_order_relaxed)) return makeString(env, kCancelled);
    common_chat_prompt formatted;
    try {
        if (!formatUserPrompt(userText, formatted)) {
            throwIllegalState(env, "Could not apply the GGUF Jinja chat template");
            return nullptr;
        }
    } catch (const std::exception & error) {
        AQX_LOGE("Qwen Jinja prompt rendering failed: %s", error.what());
        llama_memory_clear(llama_get_memory(g_context), true);
        throwIllegalState(env, "Qwen chat-template rendering failed");
        return nullptr;
    }
    std::vector<llama_token> promptTokens;
    if (!tokenizePrompt(formatted, promptTokens)) {
        throwIllegalState(env, "Prompt tokenization failed");
        return nullptr;
    }
    if (promptTokens.empty() || promptTokens.size() > static_cast<size_t>(INT32_MAX)) {
        throwIllegalState(env, "Prompt token count is invalid");
        return nullptr;
    }
    if (promptTokens.size() + static_cast<size_t>(maxTokens) > llama_n_ctx(g_context)) {
        throwIllegalState(env, "Prompt and requested output exceed the configured context window");
        return nullptr;
    }

    // n_batch is deliberately capped at 256 for mobile memory use. Feed long
    // prompts in chunks instead of submitting a batch larger than n_batch.
    const size_t batchLimit = static_cast<size_t>(llama_n_batch(g_context));
    if (batchLimit == 0U) {
        throwIllegalState(env, "Runtime reported an invalid batch size");
        return nullptr;
    }
    llama_memory_clear(llama_get_memory(g_context), true);
    for (size_t offset = 0; offset < promptTokens.size();) {
        if (g_cancel_requested.load(std::memory_order_relaxed)) {
            llama_memory_clear(llama_get_memory(g_context), true);
            return makeString(env, kCancelled);
        }
        const size_t remaining = promptTokens.size() - offset;
        const size_t chunkSize = std::min(remaining, batchLimit);
        llama_batch promptBatch = llama_batch_get_one(
            promptTokens.data() + offset, static_cast<int32_t>(chunkSize));
        if (llama_decode(g_context, promptBatch) != 0) {
            llama_memory_clear(llama_get_memory(g_context), true);
            throwIllegalState(env, "Prompt evaluation failed");
            return nullptr;
        }
        offset += chunkSize;
    }

    if (g_cancel_requested.load(std::memory_order_relaxed)) {
        llama_memory_clear(llama_get_memory(g_context), true);
        return makeString(env, kCancelled);
    }
    llama_sampler_chain_params samplerParams = llama_sampler_chain_default_params();
    llama_sampler * sampler = llama_sampler_chain_init(samplerParams);
    if (!sampler) {
        llama_memory_clear(llama_get_memory(g_context), true);
        throwIllegalState(env, "Sampler initialization failed");
        return nullptr;
    }
    // Qwen3.5 non-thinking text defaults from the pinned model card:
    // temperature=1.0, top_p=1.0, top_k=20, presence_penalty=2.0.
    llama_sampler_chain_add(sampler, llama_sampler_init_top_k(20));
    llama_sampler_chain_add(sampler, llama_sampler_init_top_p(1.0f, 1));
    llama_sampler_chain_add(sampler, llama_sampler_init_penalties(
        llama_vocab_n_tokens(g_vocab), 64, 1.0f, 0.0f, 2.0f));
    llama_sampler_chain_add(sampler, llama_sampler_init_temp(temperature));
    llama_sampler_chain_add(sampler, llama_sampler_init_dist(LLAMA_DEFAULT_SEED));

    std::string output;
    for (int i = 0; i < maxTokens; ++i) {
        if (g_cancel_requested.load(std::memory_order_relaxed)) {
            llama_sampler_free(sampler);
            llama_memory_clear(llama_get_memory(g_context), true);
            return makeString(env, kCancelled);
        }
        const llama_token token = llama_sampler_sample(sampler, g_context, -1);
        // In the pinned v1.2.0 API, llama_sampler_sample() also accepts the token.
        // Do not call llama_sampler_accept() again: that would double-advance state.
        if (llama_vocab_is_eog(g_vocab, token)) break;
        if (!appendTokenPiece(token, output)) {
            llama_sampler_free(sampler);
            llama_memory_clear(llama_get_memory(g_context), true);
            throwIllegalState(env, "Token decoding failed");
            return nullptr;
        }
        if (i + 1 == maxTokens) break;
        if (g_cancel_requested.load(std::memory_order_relaxed)) {
            llama_sampler_free(sampler);
            llama_memory_clear(llama_get_memory(g_context), true);
            return makeString(env, kCancelled);
        }
        llama_token next = token;
        llama_batch nextBatch = llama_batch_get_one(&next, 1);
        if (llama_decode(g_context, nextBatch) != 0) {
            llama_sampler_free(sampler);
            llama_memory_clear(llama_get_memory(g_context), true);
            throwIllegalState(env, "Generation decode failed");
            return nullptr;
        }
    }
    llama_sampler_free(sampler);
    llama_memory_clear(llama_get_memory(g_context), true);
    return makeString(env, output);
}

extern "C" JNIEXPORT void JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeResetCancelFlag(JNIEnv *, jobject) {
    g_cancel_requested.store(false, std::memory_order_relaxed);
}

extern "C" JNIEXPORT void JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeCancelGeneration(JNIEnv *, jobject) {
    g_cancel_requested.store(true, std::memory_order_relaxed);
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeUnloadModel(JNIEnv *, jobject) {
    g_cancel_requested.store(true, std::memory_order_relaxed);
    std::lock_guard<std::mutex> lock(g_mutex);
    unloadLocked();
    return JNI_TRUE;
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_aiquantx_airuntime_NativeRuntime_nativeIsLoaded(JNIEnv *, jobject) {
    std::lock_guard<std::mutex> lock(g_mutex);
    return (g_model != nullptr && g_context != nullptr && g_vocab != nullptr) ? JNI_TRUE : JNI_FALSE;
}
