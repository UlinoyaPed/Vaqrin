#include <climits>
#include <cstddef>
#include <cstdint>

#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/kdf.h>

extern "C" {

uintptr_t __vqr_crypto_digest_new(int32_t wide) {
    auto *ctx = EVP_MD_CTX_new();
    if (!ctx) return 0;
    if (EVP_DigestInit_ex(ctx, wide ? EVP_sha512() : EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(ctx);
        return 0;
    }
    return reinterpret_cast<uintptr_t>(ctx);
}

int32_t __vqr_crypto_digest_update(uintptr_t handle, const uint8_t *data, size_t length) {
    return EVP_DigestUpdate(reinterpret_cast<EVP_MD_CTX *>(handle), data, length);
}

int32_t __vqr_crypto_digest_finish(uintptr_t handle, uint8_t *out) {
    return EVP_DigestFinal_ex(reinterpret_cast<EVP_MD_CTX *>(handle), out, nullptr);
}

void __vqr_crypto_digest_free(uintptr_t handle) {
    EVP_MD_CTX_free(reinterpret_cast<EVP_MD_CTX *>(handle));
}

uintptr_t __vqr_crypto_hmac_new(const uint8_t *key, size_t length) {
    const uint8_t zero = 0;
    // Empty and single-zero keys have identical padded HMAC key blocks.
    auto *secret = EVP_PKEY_new_raw_private_key(EVP_PKEY_HMAC, nullptr,
                                                length ? key : &zero, length ? length : 1);
    if (!secret) return 0;
    auto *ctx = EVP_MD_CTX_new();
    const bool ok = ctx && EVP_DigestSignInit(ctx, nullptr, EVP_sha256(), nullptr, secret) == 1;
    EVP_PKEY_free(secret);
    if (!ok) {
        EVP_MD_CTX_free(ctx);
        return 0;
    }
    return reinterpret_cast<uintptr_t>(ctx);
}

int32_t __vqr_crypto_hmac_update(uintptr_t handle, const uint8_t *data, size_t length) {
    return EVP_DigestSignUpdate(reinterpret_cast<EVP_MD_CTX *>(handle), data, length);
}

int32_t __vqr_crypto_hmac_finish(uintptr_t handle, uint8_t *out) {
    size_t length = 32;
    return EVP_DigestSignFinal(reinterpret_cast<EVP_MD_CTX *>(handle), out, &length) == 1 && length == 32;
}

int32_t __vqr_crypto_pbkdf2(const uint8_t *password, size_t pw_length, const uint8_t *salt,
                            size_t salt_length, uint32_t rounds, uint8_t *out, size_t length) {
    if (pw_length > INT_MAX || salt_length > INT_MAX || length > INT_MAX || !rounds || rounds > INT_MAX)
        return 0;
    return PKCS5_PBKDF2_HMAC(reinterpret_cast<const char *>(password), static_cast<int>(pw_length),
                            salt, static_cast<int>(salt_length), static_cast<int>(rounds),
                            EVP_sha256(), static_cast<int>(length), out);
}

int32_t __vqr_crypto_equal(const uint8_t *left, const uint8_t *right, size_t length) {
    return CRYPTO_memcmp(left, right, length) == 0;
}

void __vqr_crypto_cleanse(uint8_t *data, size_t length) {
    OPENSSL_cleanse(data, length);
}

int32_t __vqr_crypto_hkdf(const uint8_t *key, size_t key_length, const uint8_t *salt,
                          size_t salt_length, const uint8_t *info, size_t info_length,
                          uint8_t *output, size_t length) {
    if (key_length > INT_MAX || salt_length > INT_MAX || info_length > INT_MAX || length > 255 * 32)
        return 0;
    auto *ctx = EVP_PKEY_CTX_new_id(EVP_PKEY_HKDF, nullptr);
    if (!ctx) return 0;
    size_t produced = length;
    const bool ok = EVP_PKEY_derive_init(ctx) == 1 &&
        EVP_PKEY_CTX_set_hkdf_md(ctx, EVP_sha256()) == 1 &&
        EVP_PKEY_CTX_set1_hkdf_salt(ctx, salt, static_cast<int>(salt_length)) == 1 &&
        EVP_PKEY_CTX_set1_hkdf_key(ctx, key, static_cast<int>(key_length)) == 1 &&
        EVP_PKEY_CTX_add1_hkdf_info(ctx, info, static_cast<int>(info_length)) == 1 &&
        EVP_PKEY_derive(ctx, output, &produced) == 1 && produced == length;
    EVP_PKEY_CTX_free(ctx);
    return ok;
}

// The tag follows the ciphertext. Decrypted bytes are never returned on failure.
int32_t __vqr_crypto_aes_gcm(int32_t seal, const uint8_t *key, size_t key_length,
                             const uint8_t *nonce, const uint8_t *input, size_t length,
                             const uint8_t *aad, size_t aad_length, uint8_t *output) {
    constexpr int tag_size = 16;
    const EVP_CIPHER *cipher = key_length == 16 ? EVP_aes_128_gcm() :
        key_length == 24 ? EVP_aes_192_gcm() : key_length == 32 ? EVP_aes_256_gcm() : nullptr;
    if (!cipher || length > INT_MAX || aad_length > INT_MAX || (!seal && length < tag_size))
        return 0;
    auto *ctx = EVP_CIPHER_CTX_new();
    if (!ctx) return 0;
    const int payload = static_cast<int>(length) - (seal ? 0 : tag_size);
    int written = 0, final = 0, ignored = 0;
    bool ok = EVP_CipherInit_ex(ctx, cipher, nullptr, key, nonce, seal) == 1 &&
        EVP_CipherUpdate(ctx, nullptr, &ignored, aad, static_cast<int>(aad_length)) == 1 &&
        EVP_CipherUpdate(ctx, output, &written, input, payload) == 1 &&
        written == payload;
    if (ok && !seal)
        ok = EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_GCM_SET_TAG, tag_size,
                                 const_cast<uint8_t *>(input + payload)) == 1;
    uint8_t tail[EVP_MAX_BLOCK_LENGTH];
    int32_t status = 0;
    if (ok) {
        if (EVP_CipherFinal_ex(ctx, tail, &final) != 1)
            status = seal ? 0 : -1;
        else if (final == 0 && (!seal || EVP_CIPHER_CTX_ctrl(
                     ctx, EVP_CTRL_GCM_GET_TAG, tag_size, output + payload) == 1))
            status = 1;
    }
    if (status != 1 && !seal) OPENSSL_cleanse(output, static_cast<size_t>(payload));
    OPENSSL_cleanse(tail, sizeof tail);
    EVP_CIPHER_CTX_free(ctx);
    return status;
}

}
