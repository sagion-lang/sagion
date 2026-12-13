#include <stdio.h>
int main(void) { long n = 0; long total = 0; while (n < 5000000) { total += n; n += 1; } printf("%ld\n", total); return 0; }
