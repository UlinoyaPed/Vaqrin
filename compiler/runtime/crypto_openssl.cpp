#include <climits>
#include <cstddef>
#include <cstdint>

#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/hmac.h>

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

int32_t __vqr_crypto_hmac(const uint8_t *key, size_t key_length, const uint8_t *data,
                          size_t length, uint8_t *out) {
    if (key_length > INT_MAX) return 0;
    return HMAC(EVP_sha256(), key, static_cast<int>(key_length), data, length, out, nullptr) != nullptr;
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

}
