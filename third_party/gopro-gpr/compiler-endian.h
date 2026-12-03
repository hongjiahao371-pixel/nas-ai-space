/* The bundled DNG SDK predates GCC's Linux/AArch64 target macros. */
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__) && defined(__ORDER_BIG_ENDIAN__)
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
#define qDNGLittleEndian 1
#elif __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__
#define qDNGLittleEndian 0
#endif
#endif
