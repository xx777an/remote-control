#pragma once
#include <windows.h>
#include <bcrypt.h>
#include <wincrypt.h>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <string>
#include <vector>
#include <array>
#include <algorithm>
#ifndef BCRYPT_KDF_RAW_SECRET
#define BCRYPT_KDF_RAW_SECRET L"TRUNCATE"
#endif
#ifndef BCRYPT_ECDH_PUBLIC_P256_MAGIC
#define BCRYPT_ECDH_PUBLIC_P256_MAGIC 0x314B4345
#endif

namespace ucrypto {

inline bool b64enc(const std::vector<uint8_t>& in, std::string& out) {
    DWORD n = 0;
    if (!CryptBinaryToStringA(in.empty() ? (const BYTE*)"" : in.data(), (DWORD)in.size(),
                              CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, NULL, &n)) return false;
    out.assign(n, '\0');
    if (!CryptBinaryToStringA(in.empty() ? (const BYTE*)"" : in.data(), (DWORD)in.size(),
                              CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF, &out[0], &n)) return false;
    out.resize(n);
    while (!out.empty() && (out.back() == '\r' || out.back() == '\n' || out.back() == '\0')) out.pop_back();
    return true;
}
inline bool b64dec(const std::string& s, std::vector<uint8_t>& out) {
    DWORD n = 0;
    if (!CryptStringToBinaryA(s.c_str(), (DWORD)s.size(), CRYPT_STRING_BASE64, NULL, &n, NULL, NULL)) return false;
    out.assign(n, 0);
    if (n && !CryptStringToBinaryA(s.c_str(), (DWORD)s.size(), CRYPT_STRING_BASE64, out.data(), &n, NULL, NULL)) return false;
    out.resize(n);
    return true;
}
inline bool hexdec(const std::string& s, std::vector<uint8_t>& out) {
    if (s.size() % 2) return false;
    out.clear();
    for (size_t i = 0; i + 1 < s.size(); i += 2) {
        auto h = [](char c) -> int {
            if (c >= '0' && c <= '9') return c - '0';
            if (c >= 'a' && c <= 'f') return c - 'a' + 10;
            if (c >= 'A' && c <= 'F') return c - 'A' + 10;
            return -1;
        };
        int a = h(s[i]), b = h(s[i + 1]);
        if (a < 0 || b < 0) return false;
        out.push_back((uint8_t)((a << 4) | b));
    }
    return true;
}
inline std::string hexenc(const uint8_t* p, size_t n) {
    static const char* hx = "0123456789abcdef";
    std::string s;
    s.reserve(n * 2);
    for (size_t i = 0; i < n; ++i) { s.push_back(hx[p[i] >> 4]); s.push_back(hx[p[i] & 15]); }
    return s;
}
inline bool randbytes(uint8_t* p, size_t n) {
    return BCryptGenRandom(NULL, p, (ULONG)n, BCRYPT_USE_SYSTEM_PREFERRED_RNG) == 0;
}
inline bool hmac_sha256(const std::vector<uint8_t>& key, const std::vector<uint8_t>& data, std::vector<uint8_t>& out) {
    BCRYPT_ALG_HANDLE alg = NULL;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, BCRYPT_ALG_HANDLE_HMAC_FLAG) != 0) return false;
    BCRYPT_HASH_HANDLE h = NULL;
    bool ok = BCryptCreateHash(alg, &h, NULL, 0, (PUCHAR)(key.empty() ? NULL : key.data()),
                               (ULONG)key.size(), 0) == 0;
    if (ok) ok = BCryptHashData(h, (PUCHAR)(data.empty() ? NULL : data.data()), (ULONG)data.size(), 0) == 0;
    out.assign(32, 0);
    if (ok) ok = BCryptFinishHash(h, out.data(), 32, 0) == 0;
    if (h) BCryptDestroyHash(h);
    BCryptCloseAlgorithmProvider(alg, 0);
    return ok;
}
inline bool hkdf32(const std::vector<uint8_t>& ikm, const std::vector<uint8_t>& salt,
                   const std::vector<uint8_t>& info, std::vector<uint8_t>& out) {
    std::vector<uint8_t> prk;
    if (!hmac_sha256(salt, ikm, prk)) return false;
    std::vector<uint8_t> d = info;
    d.push_back(1);
    return hmac_sha256(prk, d, out);
}
inline bool aes_gcm_encrypt(const std::vector<uint8_t>& key, const uint8_t nonce[12],
                            const std::vector<uint8_t>& aad, const std::vector<uint8_t>& in,
                            std::vector<uint8_t>& out) {
    BCRYPT_ALG_HANDLE alg = NULL; BCRYPT_KEY_HANDLE hk = NULL;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_AES_ALGORITHM, NULL, 0) != 0) return false;
    if (BCryptSetProperty(alg, BCRYPT_CHAINING_MODE, (PUCHAR)BCRYPT_CHAIN_MODE_GCM,
                          (ULONG)sizeof(BCRYPT_CHAIN_MODE_GCM), 0) != 0) {
        BCryptCloseAlgorithmProvider(alg, 0); return false;
    }
    if (BCryptGenerateSymmetricKey(alg, &hk, NULL, 0, (PUCHAR)key.data(), (ULONG)key.size(), 0) != 0) {
        BCryptCloseAlgorithmProvider(alg, 0); return false;
    }
    BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO info;
    BCRYPT_INIT_AUTH_MODE_INFO(info);
    info.pbNonce = (PUCHAR)nonce; info.cbNonce = 12;
    info.pbAuthData = (PUCHAR)(aad.empty() ? NULL : aad.data()); info.cbAuthData = (ULONG)aad.size();
    uint8_t tag[16]; info.pbTag = tag; info.cbTag = 16;
    out.assign(in.size(), 0);
    ULONG cb = 0;
    NTSTATUS st = BCryptEncrypt(hk, (PUCHAR)(in.empty() ? NULL : in.data()), (ULONG)in.size(),
                                &info, NULL, 0, out.empty() ? NULL : out.data(), (ULONG)out.size(), &cb, 0);
    bool ok = st == 0;
    if (ok) { out.resize(cb); out.insert(out.end(), tag, tag + 16); }
    BCryptDestroyKey(hk); BCryptCloseAlgorithmProvider(alg, 0);
    return ok;
}
inline bool aes_gcm_decrypt(const std::vector<uint8_t>& key, const uint8_t nonce[12],
                            const std::vector<uint8_t>& aad, const std::vector<uint8_t>& in,
                            std::vector<uint8_t>& out) {
    if (in.size() < 16) return false;
    size_t clen = in.size() - 16;
    BCRYPT_ALG_HANDLE alg = NULL; BCRYPT_KEY_HANDLE hk = NULL;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_AES_ALGORITHM, NULL, 0) != 0) return false;
    if (BCryptSetProperty(alg, BCRYPT_CHAINING_MODE, (PUCHAR)BCRYPT_CHAIN_MODE_GCM,
                          (ULONG)sizeof(BCRYPT_CHAIN_MODE_GCM), 0) != 0) {
        BCryptCloseAlgorithmProvider(alg, 0); return false;
    }
    if (BCryptGenerateSymmetricKey(alg, &hk, NULL, 0, (PUCHAR)key.data(), (ULONG)key.size(), 0) != 0) {
        BCryptCloseAlgorithmProvider(alg, 0); return false;
    }
    BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO info;
    BCRYPT_INIT_AUTH_MODE_INFO(info);
    info.pbNonce = (PUCHAR)nonce; info.cbNonce = 12;
    info.pbAuthData = (PUCHAR)(aad.empty() ? NULL : aad.data()); info.cbAuthData = (ULONG)aad.size();
    info.pbTag = (PUCHAR)(in.data() + clen); info.cbTag = 16;
    out.assign(clen, 0);
    ULONG cb = 0;
    NTSTATUS st = BCryptDecrypt(hk, (PUCHAR)(clen ? in.data() : NULL), (ULONG)clen,
                                &info, NULL, 0, out.empty() ? NULL : out.data(), (ULONG)out.size(), &cb, 0);
    bool ok = st == 0;
    if (ok) out.resize(cb);
    BCryptDestroyKey(hk); BCryptCloseAlgorithmProvider(alg, 0);
    return ok;
}

class UdpCrypto {
public:
    bool want_secure = false, have_session = false;
    std::vector<uint8_t> psk, video_key, ctrl_key, client_pub, nonce_c, host_pub, nonce_s,
                         hmac_tag, transcript, nonce_prefix;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_KEY_HANDLE key = NULL;

    ~UdpCrypto() { if (key) BCryptDestroyKey(key); if (alg) BCryptCloseAlgorithmProvider(alg, 0); }

    bool init(const std::string& token_hex) {
        if (token_hex.empty()) return true;
        want_secure = true;
        if (!hexdec(token_hex, psk) || psk.empty()) psk.assign(token_hex.begin(), token_hex.end());
        if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_ECDH_P256_ALGORITHM, NULL, 0) != 0) return false;
        if (BCryptGenerateKeyPair(alg, &key, 256, 0) != 0) return false;
        if (BCryptFinalizeKeyPair(key, 0) != 0) return false;
        uint8_t blob[96]; ULONG cb = 0;
        if (BCryptExportKey(key, NULL, BCRYPT_ECCPUBLIC_BLOB, blob, sizeof(blob), &cb, 0) != 0 || cb < 72) return false;
        client_pub.assign(blob + 8, blob + 72);
        nonce_c.assign(16, 0);
        if (!randbytes(nonce_c.data(), 16)) return false;
        return true;
    }
    bool make_hsa(std::string& out) {
        std::vector<uint8_t> blob = client_pub;
        blob.insert(blob.end(), nonce_c.begin(), nonce_c.end());
        std::string b;
        if (!b64enc(blob, b)) return false;
        out = "HSA " + b;
        return true;
    }
    bool ecdh_secret(const std::vector<uint8_t>& peer_pub, std::vector<uint8_t>& z) {
        uint8_t blob[72];
        uint32_t magic = BCRYPT_ECDH_PUBLIC_P256_MAGIC, cbk = 32;
        memcpy(blob, &magic, 4); memcpy(blob + 4, &cbk, 4);
        memcpy(blob + 8, peer_pub.data(), 64);
        BCRYPT_KEY_HANDLE peer = NULL;
        if (BCryptImportKeyPair(alg, NULL, BCRYPT_ECCPUBLIC_BLOB, &peer, blob, sizeof(blob), 0) != 0) return false;
        BCRYPT_SECRET_HANDLE sec = NULL;
        bool ok = BCryptSecretAgreement(key, peer, &sec, 0) == 0;
        z.assign(32, 0);
        if (ok) {
            ULONG rb = 0;
            ok = BCryptDeriveKey(sec, BCRYPT_KDF_RAW_SECRET, NULL, z.data(), 32, &rb, 0) == 0 && rb >= 32;
            if (ok) std::reverse(z.begin(), z.end()); // CNG raw secret is little-endian; protocol uses big-endian
        }
        if (sec) BCryptDestroySecret(sec);
        BCryptDestroyKey(peer);
        return ok;
    }
    bool handle_hsb(const std::string& msg, std::string& hsc, std::string& err) {
        if (msg.rfind("HSB ", 0) != 0) { err = "not hsb"; return false; }
        std::vector<uint8_t> blob;
        if (!b64dec(msg.substr(4), blob) || blob.size() < 164) { err = "hsb short"; return false; }
        host_pub.assign(blob.begin(), blob.begin() + 64);
        nonce_s.assign(blob.begin() + 64, blob.begin() + 80);
        hmac_tag.assign(blob.begin() + 80, blob.begin() + 112);
        std::vector<uint8_t> wct(blob.begin() + 112, blob.begin() + 160);
        nonce_prefix.assign(blob.begin() + 160, blob.begin() + 164);
        const char* pref = "rtc-hs-v1|";
        transcript.assign(pref, pref + strlen(pref));
        transcript.insert(transcript.end(), client_pub.begin(), client_pub.end());
        transcript.insert(transcript.end(), host_pub.begin(), host_pub.end());
        transcript.insert(transcript.end(), nonce_c.begin(), nonce_c.end());
        transcript.insert(transcript.end(), nonce_s.begin(), nonce_s.end());
        std::vector<uint8_t> expect;
        if (!hmac_sha256(psk, transcript, expect) || expect.size() != hmac_tag.size() ||
            memcmp(expect.data(), hmac_tag.data(), 32) != 0) { err = "hsb hmac mismatch"; return false; }
        std::vector<uint8_t> z, wrapkey;
        if (!ecdh_secret(host_pub, z)) { err = "ecdh failed"; return false; }
        std::vector<uint8_t> salt = nonce_c; salt.insert(salt.end(), nonce_s.begin(), nonce_s.end());
        std::string winfo = "rtc-video-wrap-v1";
        std::vector<uint8_t> info(winfo.begin(), winfo.end());
        if (!hkdf32(z, salt, info, wrapkey)) { err = "hkdf failed"; return false; }
        uint8_t wnonce[12];
        memcpy(wnonce, nonce_c.data(), 4); memcpy(wnonce + 4, nonce_s.data(), 8);
        if (!aes_gcm_decrypt(wrapkey, wnonce, transcript, wct, video_key) || video_key.size() != 32) {
            err = "wrap decrypt failed"; return false;
        }
        std::string cinfo = "rtc-ctrl-v1";
        std::vector<uint8_t> cvec(cinfo.begin(), cinfo.end());
        if (!hmac_sha256(video_key, cvec, ctrl_key)) { err = "ctrl hmac failed"; return false; }
        std::string cp = "rtc-hs-confirm-v1|";
        std::vector<uint8_t> cdata(cp.begin(), cp.end());
        cdata.insert(cdata.end(), transcript.begin(), transcript.end());
        cdata.insert(cdata.end(), hmac_tag.begin(), hmac_tag.end());
        std::vector<uint8_t> confirm;
        if (!hmac_sha256(psk, cdata, confirm)) { err = "confirm failed"; return false; }
        std::string b;
        if (!b64enc(confirm, b)) return false;
        hsc = "HSC " + b;
        have_session = true;
        return true;
    }
    bool encrypt_frame(const std::vector<uint8_t>& in, uint32_t magic, uint32_t epoch,
                       uint32_t fid, uint32_t pts, std::vector<uint8_t>& out) const {
        if (!want_secure || !have_session) { out = in; return true; }
        uint8_t nonce[12];
        memcpy(nonce, nonce_prefix.data(), 4);
        memcpy(nonce + 4, &epoch, 4); memcpy(nonce + 8, &fid, 4);
        uint32_t aad[4] = { magic, epoch, fid, pts };
        std::vector<uint8_t> aad_v((uint8_t*)aad, (uint8_t*)aad + 16);
        return aes_gcm_encrypt(video_key, nonce, aad_v, in, out);
    }
    bool decrypt_frame(const std::vector<uint8_t>& in, uint32_t magic, uint32_t epoch,
                       uint32_t fid, uint32_t pts, std::vector<uint8_t>& out) const {
        if (!want_secure || !have_session) { out = in; return true; }
        uint8_t nonce[12];
        memcpy(nonce, nonce_prefix.data(), 4);
        memcpy(nonce + 4, &epoch, 4); memcpy(nonce + 8, &fid, 4);
        uint32_t aad[4] = { magic, epoch, fid, pts };
        std::vector<uint8_t> aad_v((uint8_t*)aad, (uint8_t*)aad + 16);
        return aes_gcm_decrypt(video_key, nonce, aad_v, in, out);
    }
    std::string wrap_control(const std::string& inner) const {
        if (!have_session) return std::string();
        std::string cp = "rtc-ctrl-v1";
        std::vector<uint8_t> key = ctrl_key;
        std::vector<uint8_t> d(inner.begin(), inner.end());
        std::vector<uint8_t> mac;
        if (!hmac_sha256(key, d, mac)) return std::string();
        return "SEC " + hexenc(mac.data(), mac.size()) + " " + inner;
    }
};

} // namespace ucrypto
