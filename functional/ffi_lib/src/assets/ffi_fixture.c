int FrondFixtureValue(void) {
    return 42;
}

void FrondFixtureWrite(unsigned char *buffer) {
    buffer[0] = 42;
}

void FrondFixtureNoop(void) { }
